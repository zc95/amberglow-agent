"""注册工具、生成模型可见的参数声明，并校验和分发每次调用。"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from inspect import isawaitable
from time import perf_counter

from openai.types.chat import ChatCompletionToolParam
from pydantic import BaseModel, ValidationError

from app.agent.tools import ToolContext, ToolOutput, ToolResult
from app.agent.tools.forecast import (
    ForecastArgs,
    SceneUnavailable,
    SnapshotExpired,
    forecast_detail,
    get_forecast,
)
from app.agent.tools.knowledge import KnowledgeArgs, search_knowledge
from app.agent.tools.nearby import (
    NearbyArgs,
    NearbyGlowArgs,
    get_nearby_glow,
    get_nearby_places,
    glow_detail,
    nearby_detail,
)
from app.schemas.chat import MemoryChange


# 步骤里只展示变更数量，避免把忘掉的设备等内容又写回操作记录。
def memory_detail(data: dict) -> str:
    return f"更新 {len(data['updated'])} 项，忘记 {len(data['forgotten'])} 项"


# Args 对应各自的参数类型，让校验得到的对象与执行函数接收的参数一致。
@dataclass(frozen=True)
class Tool[Args: BaseModel]:
    description: str
    args: type[Args]
    handler: Callable[[ToolContext, Args], dict | Awaitable[ToolOutput]]
    title: str
    detail: Callable[[dict], str]
    needs_candidates: bool = False
    edits_memory: bool = False
    automatic: bool = False


# 后端固定步骤和模型可选工具共用执行器。automatic 工具仅由后端发起。
TOOLS: dict[str, Tool] = {
    "search_knowledge": Tool(
        description="按用户问题检索已发布的摄影资料。",
        args=KnowledgeArgs,
        handler=search_knowledge,
        title="检索摄影知识库",
        detail=lambda data: f"选取 {len(data['passages'])} 段资料",
        automatic=True,
    ),
    "get_forecast": Tool(
        description="用户询问当前城市今天或明天某一场的气象指标、空气通透度、拍摄条件时必查。资料不能替代现场预报。",
        args=ForecastArgs,
        handler=lambda ctx, args: get_forecast(ctx.snap, args),
        title="查询预报",
        detail=forecast_detail,
    ),
    "get_nearby_places": Tool(
        description="列出当前城市地图范围内的周边候选地点，优先地级市。只返回地名，不含天气或排名。",
        args=NearbyArgs,
        handler=get_nearby_places,
        title="查询周边地点",
        detail=nearby_detail,
    ),
    "get_nearby_glow": Tool(
        description="从上一轮候选中选择地点，一次查询同场次多个地点的火烧云指数及其来源。",
        args=NearbyGlowArgs,
        handler=get_nearby_glow,
        title="比较周边指数",
        detail=glow_detail,
        needs_candidates=True,
    ),
    "edit_memory": Tool(
        description="用户明确长期偏好、改口或遗忘时调用。顶层是本场，profile 是长期。只传变动字段，删除传 null。",
        args=MemoryChange,
        handler=lambda ctx, args: ctx.memory.edit(args),
        title="修改拍摄记忆",
        detail=memory_detail,
        edits_memory=True,
    ),
}

# 从同一份注册表生成发给模型的声明。Python 函数和页面快照始终留在后端。
TOOL_SCHEMAS: list[ChatCompletionToolParam] = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": tool.description,
            "parameters": tool.args.model_json_schema(),
        },
    }
    for name, tool in TOOLS.items()
    if not tool.automatic
]


# 动态分发的核心。根据已核对的工具名查表，校验 JSON 参数后调用对应函数。
async def execute_tool(ctx: ToolContext, call_id: str, name: str, arguments: str) -> ToolResult:
    tool = TOOLS[name]
    started = perf_counter()
    try:
        args = tool.args.model_validate_json(arguments)
    except ValidationError:
        return ToolResult(call_id, name, {"error": f"{tool.title}的参数不符合要求。"}, 0)

    # 修改操作不走只读缓存。每次提问只接受一次合并修改，防止多次执行互相覆盖。
    if tool.edits_memory and ctx.memory.edited:
        return ToolResult(call_id, name, {"error": "本轮已修改过拍摄记忆。"}, 0)

    # 校验后再生成键，让省略默认值、JSON 空格或字段顺序差异不影响命中。
    # 每条调用仍要用自己的 ID 回传，否则模型会认为有一条调用没有结果。
    key = (name, args.model_dump_json())
    if not tool.edits_memory and key in ctx.results:
        return ToolResult(call_id, name, ctx.results[key], 0, reused=True)
    retrieval = None
    try:
        output = tool.handler(ctx, args)
        if isawaitable(output):
            result = await output
            data, retrieval = result.data, result.retrieval
        else:
            data = output
    except (SceneUnavailable, SnapshotExpired) as exc:
        data = {"error": str(exc)}
    except TimeoutError:
        # 单个工具超时不等于整个模型请求超时。其余调用仍可继续。
        data = {"error": f"{tool.title}超时，本次跳过该项。"}
    if not tool.edits_memory:
        ctx.results[key] = data
    return ToolResult(
        call_id, name, data, round((perf_counter() - started) * 1000), retrieval=retrieval
    )
