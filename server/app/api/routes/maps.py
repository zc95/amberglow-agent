"""底图按地理分区复用，气象图层只允许查询当天的有效快照。"""

from datetime import datetime
from functools import lru_cache
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response

from app.api.responses import cached_response, encode
from app.core.config import ROOT
from app.db import snapshots
from app.domain.astronomy import TZ
from app.domain.forecast import Frame
from app.domain.places import LABELS
from app.infrastructure import atlas
from app.schemas.places import BaseMap

router = APIRouter()


# x：经度除以 5 向下取整后的分区列号。
# y：纬度除以 5 向下取整后的分区行号。
@lru_cache(maxsize=64)
def tile(x: int, y: int) -> tuple[bytes, bytes, str]:
    # x、y 表示底图分区编号，和预报网格中的行列下标是两套坐标。
    path = ROOT / "data" / "geo" / f"{x}-{y}.json"
    if not path.is_file():
        raise HTTPException(404, "暂无该区域底图")
    return encode(path.read_bytes())


# x：经度除以 5 向下取整后的分区列号。
# y：纬度除以 5 向下取整后的分区行号。
# request：当前 HTTP 请求，可读取请求头和应用共享状态。
@router.get(
    "/maps/base/{x}/{y}",
    response_model=BaseMap,
    responses={304: {"description": "底图未变更"}, 404: {"description": "无此分区"}},
)
def base_map(x: int, y: int, request: Request) -> Response:
    """按经纬度分别除以 5 并向下取整所得的分区编号读取底图。"""
    return cached_response(request, tile(x, y))


# snapshot_id：锁定生成预报时的数据版本，避免读到另一轮更新。
# kind：cloud 表示云量及鲜艳度，aod 表示气溶胶。
# request：当前 HTTP 请求，可读取请求头和应用共享状态。
@router.get("/maps/{snapshot_id}/{kind}")
async def maps(snapshot_id: UUID, kind: Literal["cloud", "aod"], request: Request) -> list[Frame]:
    # 跨日后区域格点可能已属于下一批预报，要求页面先更新快照。
    snap = await snapshots.by_id(str(snapshot_id))
    if (
        not snap
        or not snap.events
        or snap.events[0].day != datetime.now(TZ).date()
        or snap.city not in LABELS
    ):
        raise HTTPException(404, "预报已过期，请刷新预报。")
    frames = await atlas.regional(request.app.state.client, snap.city, snap.events, kind)
    if not frames:
        raise HTTPException(503, "区域图暂不可用，请稍后再试。")
    return frames
