"""查询当前地图范围的候选地点，并读取候选地点的指数。"""

import asyncio
from itertools import batched
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.agent.tools import ToolContext
from app.agent.tools.forecast import ForecastArgs, select_event
from app.core.config import settings
from app.domain.places import LABELS
from app.infrastructure.atlas import COMPARISON_LIMIT, comparison_places
from app.services.region import load_region, place_glow, region_frame


# 模型只能指定地点类型和数量，查询中心固定为页面所选地点。
class NearbyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    limit: int = Field(default=3, ge=1, le=COMPARISON_LIMIT, description="候选地点数量，默认 3 个")
    scope: Literal["places", "cities", "districts"] = Field(
        default="places", description="周边城市选 cities，区县选 districts，普通地点选 places"
    )


# 在地图范围和距离上限内就近选取，不请求外部天气接口。
def get_nearby_places(ctx: ToolContext, args: NearbyArgs) -> dict:
    keys = comparison_places(ctx.snap.city, scope=args.scope)[: args.limit]
    places = {LABELS[key]: key for key in keys}
    ctx.candidates.update(places)
    # 历史中的待确认目标可能与页面不同。仅回传本次查询需要的场次字段。
    return {
        "city": LABELS[ctx.snap.city],
        "scope": args.scope,
        "radius_km": settings.nearby_radius_km,
        "places": list(places),
        "current_scene": ctx.scene.model_dump(
            mode="json", include={"day", "period", "forecast_model"}
        ),
    }


# 复用当前城市的日期、早晚和模式规则，只多接收一组已返回的候选地名。
class NearbyGlowArgs(ForecastArgs):
    places: list[str] = Field(
        min_length=1, max_length=COMPARISON_LIMIT, description="从本次候选列表选出的原始地名"
    )


# 模型只能在候选中选择。按名称反查受信任的地点键，禁止模型传经纬度或快照 ID。
async def get_nearby_glow(ctx: ToolContext, args: NearbyGlowArgs) -> dict:
    if not set(args.places).issubset(ctx.candidates):
        return {"error": "只能查询本次返回的候选地点。"}
    event = select_event(ctx.snap, args.day, args.period)
    frame = region_frame(ctx.snap, event)
    fallback = False
    if frame is None and ctx.weather is not None:
        # 等待同快照的完整地图。冷启动先保留基础格点，辅助请求超时仍有数据可用。
        try:
            async with asyncio.timeout(8):
                if region_frame(ctx.snap, event, allow_preview=True) is None:
                    await load_region(ctx.weather, ctx.snap, preview=True)
                await load_region(ctx.weather, ctx.snap)
        except (TimeoutError, httpx.HTTPError):
            if region_frame(ctx.snap, event, allow_preview=True) is None:
                return {"error": "区域预报暂不可用，请稍后重试。"}
        frame = region_frame(ctx.snap, event)
        if frame is None:
            frame = region_frame(ctx.snap, event, allow_preview=True)
            fallback = frame is not None
    if frame is None:
        return {"error": "当前快照的区域图尚未加载或已过期，请加载地图后再试。"}
    # 每个地点独立取数。一处失败时保留其他读数，空值不能写成指数 0。
    readings = []
    for name in dict.fromkeys(args.places):
        try:
            readings.append(
                {
                    "key": ctx.candidates[name],
                    **place_glow(frame, ctx.candidates[name], event, args.forecast_model),
                }
            )
        except TimeoutError:
            readings.append(
                {
                    "key": ctx.candidates[name],
                    "city": name,
                    "source": "查询超时",
                    "glow_index": None,
                }
            )
    return {
        "day": args.day.isoformat(),
        "period": args.period,
        "forecast_model": args.forecast_model,
        "readings": readings,
        **({"preview": True} if fallback else {}),
        "partial": fallback or any(row["glow_index"] is None for row in readings),
    }


# 周边查询只提供候选地名，不能把候选顺序解释为观赏条件排名。
def nearby_detail(data: dict) -> str:
    category = {"cities": "城市", "districts": "区县", "places": "地点"}[data["scope"]]
    return f"{data['city']}直线 {data['radius_km']} 公里内 · {len(data['places'])} 个候选{category}"


# 直接展示每项的来源，即使指数相同，也能核对模型实际查询了哪些地点。
def glow_detail(data: dict) -> str:
    period = "朝霞" if data["period"] == "morning" else "晚霞"
    places = "、".join(f"{row['city']}（{row['source']}）" for row in data["readings"])
    notice = "区域数据未补齐，沿用预览 · " if data.get("preview") else ""
    return f"{notice}{data['day']} {period} · {data['forecast_model']} · {places}"


def comparison_cards(ctx: ToolContext) -> list[dict]:
    """用本轮成功的工具读数生成卡片。同场次补查时合并地点，保留不同模式的独立读数。"""
    groups = {}
    previews = set()
    for (method, _), data in ctx.results.items():
        if method != "get_nearby_glow" or "error" in data:
            continue
        scene = (data["day"], data["period"], data["forecast_model"])
        if data.get("preview"):
            previews.add(scene)
        places = groups.setdefault(scene, {})
        for row in data["readings"]:
            places[row["key"]] = row
    return [
        {
            "type": "nearby_glow",
            "version": 1,
            "data": {
                "day": day,
                "period": period,
                "forecast_model": model,
                **({"preview": True} if (day, period, model) in previews else {}),
                "readings": list(rows),
            },
        }
        for (day, period, model), places in groups.items()
        # 每张卡片可容纳城市和区县两批结果，超出时另起一张。
        for rows in batched(places.values(), 2 * COMPARISON_LIMIT, strict=False)
    ]
