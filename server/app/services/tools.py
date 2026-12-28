"""拍摄助手的只读工具注册表。模型选择工具，后端限定权限并执行。"""

from collections.abc import Callable
from dataclasses import dataclass
from time import perf_counter

from openai.types.chat import ChatCompletionToolParam
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.domain.forecast import Snapshot
from app.domain.places import LABELS
from app.infrastructure.atlas import nearby_places
from app.services.forecast_tool import (
    ForecastArgs,
    SceneUnavailable,
    SnapshotExpired,
    get_forecast,
)


# 只允许模型指定返回数量。查询中心固定为页面的城市，不能传入其他城市或快照。
class NearbyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    limit: int = Field(default=3, ge=1, le=5, description="候选地点数量，默认 3 个")


# 复用火烧云地图的离线候选范围和排序，不请求外部天气接口。
def get_nearby_places(snap: Snapshot, args: NearbyArgs) -> dict:
    keys = nearby_places(snap.city)[: args.limit]
    return {"city": LABELS[snap.city], "places": [LABELS[key] for key in keys]}


# 步骤描述取自实际查询结果，避免模型编造查数过程。
def forecast_detail(data: dict) -> str:
    period = "朝霞" if data["period"] == "morning" else "晚霞"
    return f"{data['city']} {data['day']} {period} · {data['forecast_model']}"


# 周边查询只提供候选地名，不能把候选顺序解释为观赏条件排名。
def nearby_detail(data: dict) -> str:
    return f"{data['city']}周边 · {len(data['places'])} 个候选地点"


# Args 对应各自的参数类型，让校验得到的对象与执行函数接收的参数一致。
@dataclass(frozen=True)
class Tool[Args: BaseModel]:
    description: str
    args: type[Args]
    handler: Callable[[Snapshot, Args], dict]
    title: str
    detail: Callable[[dict], str]


# 字典的键就是模型能调用的工具名。handler 保存函数本身，注册时不会执行。
TOOLS: dict[str, Tool] = {
    "get_forecast": Tool(
        description="查询当前城市今天或明天某一场朝霞或晚霞的云量、时间和拍摄条件。",
        args=ForecastArgs,
        handler=get_forecast,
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


# 动态分发的核心。根据已核对的工具名查表，校验 JSON 参数后调用对应函数。
def execute_tool(snap: Snapshot, call_id: str, name: str, arguments: str) -> ToolResult:
    tool = TOOLS[name]
    started = perf_counter()
    try:
        args = tool.args.model_validate_json(arguments)
        data = tool.handler(snap, args)
    except ValidationError:
        data = {"error": f"{tool.title}的参数不符合要求。"}
    except (SceneUnavailable, SnapshotExpired) as exc:
        data = {"error": str(exc)}
    return ToolResult(call_id, name, data, round((perf_counter() - started) * 1000))
