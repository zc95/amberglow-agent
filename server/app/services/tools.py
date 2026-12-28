"""拍摄助手工具注册表。预报只读，记忆修改仅作用于本次请求。"""

from collections.abc import Callable
from dataclasses import dataclass, field
from time import perf_counter

from openai.types.chat import ChatCompletionToolParam
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.domain.forecast import Snapshot
from app.domain.places import LABELS
from app.infrastructure.atlas import nearby_places
from app.schemas.chat import ShootingFacts
from app.services.forecast_tool import (
    ForecastArgs,
    SceneUnavailable,
    SnapshotExpired,
    get_forecast,
    select_event,
)
from app.services.memory import ChatMemory
from app.services.region import place_glow, region_frame


# 每个问题单独创建。候选地名和内部地点键只在本次循环中有效，不跨用户或场次共享。
@dataclass
class ToolContext:
    snap: Snapshot
    memory: ChatMemory
    candidates: dict[str, str] = field(default_factory=dict)
    # 同一问题可能用不同调用 ID 重查相同数据。只在本次问答内复用只读结果。
    results: dict[tuple[str, str], dict] = field(default_factory=dict)


# 只允许模型指定返回数量。查询中心固定为页面的城市，不能传入其他城市或快照。
class NearbyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    limit: int = Field(default=3, ge=1, le=5, description="候选地点数量，默认 3 个")


# 复用火烧云地图的离线候选范围和排序，不请求外部天气接口。
def get_nearby_places(ctx: ToolContext, args: NearbyArgs) -> dict:
    keys = nearby_places(ctx.snap.city)[: args.limit]
    places = {LABELS[key]: key for key in keys}
    ctx.candidates.update(places)
    return {"city": LABELS[ctx.snap.city], "places": list(places)}


# 复用当前城市的日期、早晚和模式规则，只多接收一组已返回的候选地名。
class NearbyGlowArgs(ForecastArgs):
    places: list[str] = Field(
        min_length=1, max_length=5, description="从本次候选列表选出的原始地名"
    )


# 模型只能在候选中选择。按名称反查受信任的地点键，禁止模型传经纬度或快照 ID。
def get_nearby_glow(ctx: ToolContext, args: NearbyGlowArgs) -> dict:
    if not set(args.places).issubset(ctx.candidates):
        return {"error": "只能查询本次返回的候选地点。"}
    event = select_event(ctx.snap, args.day, args.period)
    frame = region_frame(ctx.snap, event)
    if frame is None:
        return {"error": "当前快照的区域图尚未加载或已过期，请加载地图后再试。"}
    # 每个地点独立取数。一处失败时保留其他读数，空值不能写成指数 0。
    readings = []
    for name in dict.fromkeys(args.places):
        try:
            readings.append(place_glow(frame, ctx.candidates[name], event, args.forecast_model))
        except TimeoutError:
            readings.append({"city": name, "source": "查询超时", "glow_index": None})
    return {
        "day": args.day.isoformat(),
        "period": args.period,
        "forecast_model": args.forecast_model,
        "readings": readings,
        "partial": any(row["glow_index"] is None for row in readings),
    }


# 步骤描述取自实际查询结果，避免模型编造查数过程。
def forecast_detail(data: dict) -> str:
    period = "朝霞" if data["period"] == "morning" else "晚霞"
    return f"{data['city']} {data['day']} {period} · {data['forecast_model']}"


# 周边查询只提供候选地名，不能把候选顺序解释为观赏条件排名。
def nearby_detail(data: dict) -> str:
    return f"{data['city']}周边 · {len(data['places'])} 个候选地点"


# 直接展示每项的来源，即使指数相同，也能核对模型实际查询了哪些地点。
def glow_detail(data: dict) -> str:
    period = "朝霞" if data["period"] == "morning" else "晚霞"
    places = "、".join(f"{row['city']}（{row['source']}）" for row in data["readings"])
    return f"{data['day']} {period} · {data['forecast_model']} · {places}"


# 步骤里只展示变更数量，避免把忘掉的设备等内容又写回操作记录。
def memory_detail(data: dict) -> str:
    return f"更新 {len(data['updated'])} 项，忘记 {len(data['forgotten'])} 项"


# Args 对应各自的参数类型，让校验得到的对象与执行函数接收的参数一致。
@dataclass(frozen=True)
class Tool[Args: BaseModel]:
    description: str
    args: type[Args]
    handler: Callable[[ToolContext, Args], dict]
    title: str
    detail: Callable[[dict], str]
    needs_candidates: bool = False
    edits_memory: bool = False


# 字典的键就是模型能调用的工具名。handler 保存函数本身，注册时不会执行。
TOOLS: dict[str, Tool] = {
    "get_forecast": Tool(
        description="查询当前城市今天或明天某一场朝霞或晚霞的云量、时间和拍摄条件。",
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
        description="用户明确改口、要求记住或忘记本场拍摄条件时调用。只传变更项，更新传新值，忘记传 null。",
        args=ShootingFacts,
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
]


# data 回传给模型，title 和 detail 用于页面展示。两边用同一个调用 ID。
@dataclass(frozen=True)
class ToolResult:
    call_id: str
    name: str
    data: dict
    elapsed_ms: int
    reused: bool = False


# 动态分发的核心。根据已核对的工具名查表，校验 JSON 参数后调用对应函数。
def execute_tool(ctx: ToolContext, call_id: str, name: str, arguments: str) -> ToolResult:
    tool = TOOLS[name]
    started = perf_counter()
    try:
        args = tool.args.model_validate_json(arguments)
    except ValidationError:
        return ToolResult(call_id, name, {"error": f"{tool.title}的参数不符合要求。"}, 0)

    # 修改操作不走只读缓存。每次提问只接受一次合并修改，防止多次执行互相覆盖。
    if tool.edits_memory:
        if ctx.memory.reset_history:
            return ToolResult(call_id, name, {"error": "本轮已修改过拍摄记忆。"}, 0)
        data = tool.handler(ctx, args)
        return ToolResult(call_id, name, data, round((perf_counter() - started) * 1000))

    # 校验后再生成键，让省略默认值、JSON 空格或字段顺序差异不影响命中。
    # 每条调用仍要用自己的 ID 回传，否则模型会认为有一条调用没有结果。
    key = (name, args.model_dump_json())
    if key in ctx.results:
        return ToolResult(call_id, name, ctx.results[key], 0, reused=True)
    try:
        data = tool.handler(ctx, args)
    except (SceneUnavailable, SnapshotExpired) as exc:
        data = {"error": str(exc)}
    except TimeoutError:
        # 单个工具超时不等于整个模型请求超时。其余调用仍可继续。
        data = {"error": f"{tool.title}超时，本次跳过该项。"}
    ctx.results[key] = data
    return ToolResult(call_id, name, data, round((perf_counter() - started) * 1000))
