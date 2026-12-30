"""工具共享的请求上下文与调用结果。具体工具不依赖注册表。"""

import asyncio
from dataclasses import dataclass, field

import httpx

from app.agent.memory import ChatMemory
from app.agent.rag.release import Release
from app.domain.forecast import Snapshot
from app.schemas.chat import SceneRef
from app.schemas.plan import Conditions


# 只有 data 进入模型上下文。检索统计只随步骤发送给页面。
@dataclass(frozen=True)
class ToolOutput:
    data: dict
    retrieval: dict | None = None


@dataclass(frozen=True)
class ToolStarted:
    call_id: str
    name: str


# 每个问题单独创建。候选地名和内部地点键只在本次循环中有效，不跨用户或场次共享。
@dataclass
class ToolContext:
    snap: Snapshot
    memory: ChatMemory
    scene: SceneRef
    weather: httpx.AsyncClient | None = None
    plans_enabled: bool = False
    memory_enabled: bool = True
    proposal: Conditions | None = None
    dispatch_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    candidates: dict[str, str] = field(default_factory=dict)
    # 同一问题可能用不同调用 ID 重查相同数据。只在本次问答内复用只读结果。
    results: dict[tuple[str, str], dict] = field(default_factory=dict)
    release: Release | None = None
    evidence: dict[int, dict] = field(default_factory=dict)


# data 回传给模型，title 和 detail 用于页面展示。两边用同一个调用 ID。
@dataclass(frozen=True)
class ToolResult:
    call_id: str
    name: str
    data: dict
    elapsed_ms: int
    reused: bool = False
    retrieval: dict | None = None
