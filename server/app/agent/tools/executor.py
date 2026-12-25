"""按计划顺序执行只读工具。每一步保留回答和执行记录，并交回剩余动作。"""

import asyncio
import re
from datetime import timedelta

import httpx
from langgraph.types import StreamWriter

from app.agent.contracts import NAMES, PARTICLES, State
from app.agent.memory import scene
from app.agent.tools.forecast import (
    explain,
    outlook,
    quality_question,
)
from app.agent.tools.nearby import nearby
from app.agent.tools.provenance import provenance
from app.domain.forecast import Level
from app.infrastructure.weather import directional


# s：LangGraph 当前状态，包含问题、场次和工具执行信息。
# writer：将节点执行进度发回事件流的回调。
async def execute(s: State, *, writer: StreamWriter = lambda _: None):
    e = s["event"]
    # 每次节点调用只消费队首动作。返回的剩余队列决定图继续执行还是结束。
    tool, *pending = s["todo"]
    names = []
    a, b = e.models["GFS"], e.models["ECMWF"]

    # attr：需要从两套模式中分别读取的字段名。
    # unit：数值对应的展示单位。
    def pair(attr, unit):
        # n：待展示的数值，空值表示缺测。
        def fmt(n):
            return f"{n:g}{unit}" if n is not None else "暂无数据"

        return " / ".join(fmt(getattr(m, attr)) for m in (a, b))

    match tool:
        case "surface":
            surface = e.surface
            visibility = (
                f"为 {surface.visibility_m / 1000:.1f} 公里"
                if surface.visibility_m is not None
                else "暂无数据"
            )
            fog = {True: "预计有雾，远景可能受遮挡", False: "预计无雾", None: "暂无雾的预报数据"}[
                surface.fog
            ]
            prob = surface.precipitation_probability
            rain = f"为{prob}%" if prob is not None else "暂无数据"
            if surface.precipitation_type:
                rain += f"，该小时预报有{surface.precipitation_type}"
            elif re.search("雨势|大雨|小雨|多大|雨量|强度", s["question"]):
                rain += "，没有具体雨势信息，不能用概率推断雨量"
            end = e.precipitation_end
            msg = (
                f"{scene(e)}，{e.valid_at:%H:%M} 能见度预报{visibility}，{fog}。"
                f"{end - timedelta(hours=1):%H:%M}–{end:%H:%M} 降水概率{rain}。"
            )
            question = s["question"]
            if PARTICLES.search(question) and not re.search("雨|降水|带伞|能见度|雾|霾", question):
                msg = f"{scene(e)}，{e.valid_at:%H:%M} "
            if re.search("降水|雨", question) and re.search("烧|霞|显色", question):
                msg += "强降雨可能遮住霞光。若雨区移开、太阳方向有云隙，仍可能照亮中高云。"
            pm = surface.pm2_5
            msg += (
                f"近地 PM2.5 预报为 {pm:.1f} μg/m³。"
                if pm is not None
                else "近地 PM2.5 预报暂无数据。"
            )
            if PARTICLES.search(question):
                if e.sunward_pm2_5 is not None:
                    msg += f"太阳方向附近的相邻网格为 {e.sunward_pm2_5:.1f} μg/m³。"
                msg += "细颗粒物可能影响远景对比度，仅凭近地浓度无法判断整条光路是否通透。"
            if "霾" in question:
                msg += "仅凭这些预报无法区分雾和霾。"
            if e.ended:
                msg += "这是当时的预报，无法确认现场实况。"
        case "time":
            light = e.light
            solar_name = "日出" if e.period == "morning" else "日落"
            q = s["question"]
            msg = f"{scene(e)}，太阳在 {e.solar:%H:%M} {'升起' if e.period == 'morning' else '落下'}，方位{e.direction} {e.bearing}°。"
            if re.search("月升|月落|月亮方位", q):
                # 区分当天没有月升或月落和天文计算失败，避免把缺测当作天文现象。
                missing = "当日无" if light.moon_times_available else "暂无数据"
                rise = light.moonrise.strftime("%H:%M") if light.moonrise else missing
                setting = light.moonset.strftime("%H:%M") if light.moonset else missing
                msg += f"月升 {rise}，月落 {setting}。{solar_name}时月亮高度约 {light.moon_altitude}°，方位角 {light.moon_bearing}°。"
                if light.moon_altitude < 0:
                    msg += "此时月亮在地平线下。"
            elif re.search("民用晨光|民用暮光", q):
                msg += f"民用{'晨' if e.period == 'morning' else '暮'}光 {light.civil[0]:%H:%M}–{light.civil[1]:%H:%M}。"
            else:
                windows = sorted([(light.blue, "蓝调时刻"), (light.golden, "金色时刻")])
                msg += "，".join(f"{name} {a:%H:%M}–{b:%H:%M}" for (a, b), name in windows) + "。"
                msg += f"霞光参考拍摄时段 {e.start:%H:%M}–{e.end:%H:%M}，霞光方向可能偏离太阳。"
            if e.ended:
                msg += "本场参考拍摄时段已结束，预报无法确认当时的实际遮挡。"
        case "provenance":
            msg = provenance(e, s["question"], s.get("history", []))
        case "nearby":
            msg, names = await nearby(s["client"], e, s["question"], s.get("history", []))
        case "forecast":
            layer = {"high": "高云", "mid": "中云", "low": "低云"}.get(s.get("focus"), "")
            msg = (
                outlook(e)
                if quality_question(s["question"], e)
                else explain(e, s["question"] + layer, follow_up=bool(s.get("history")))
            )
        case "wind":
            msg = f"{scene(e)}的 10 米风速预报为 {pair('wind', ' m/s')}（GFS / ECMWF）。风弱时更有利于拍摄倒影，实际波纹还取决于阵风、岸线和船只。"
        case "direction":
            if e.ended:
                msg = "这场拍摄已结束，不再查询最新方向云量。"
            else:
                try:
                    msg = await asyncio.wait_for(directional(s["client"], e), 8)
                except (TimeoutError, httpx.HTTPError, KeyError, ValueError, TypeError):
                    msg = "未能取得太阳方向的低云量，远处是否遮挡仍不确定。"
                    writer(
                        {
                            "step": "方向资料缺失",
                            "method": "partial",
                            "detail": "保留本地预报",
                            "warning": True,
                        }
                    )
        case "shooting":
            msg = s.get("explanation") or s["card"]["answer"]
        case "knowledge":
            card = s["card"]
            msg = (
                (s.get("explanation") or card["answer"])
                if card
                else "没有找到足够相关的知识卡，暂时无法解释。"
            )
            if card and card["id"] in ("WX-05", "WX-06", "WX-18"):
                value = f"为 {e.aod:.2f}" if e.aod is not None else "暂无数据"
                msg = f"{scene(e)} {e.valid_at:%H:%M} 的 AOD 预报{value}。" + msg
            if card and card["id"] == "WX-11":
                index = (
                    f"为 {e.vividness_index:.3f}（{e.vividness}）"
                    if e.vividness_index is not None
                    else "暂无数据"
                )
                msg = (
                    f"{scene(e)}的 {e.forecast_model or 'ECMWF'} 火烧云鲜艳度{index}。本站按该模式的分层云量估算显色潜力。"
                    + msg
                )
        case _:
            msg = s["scene_issue"]
    steps = [*s["steps"], NAMES[tool]]
    # 每步检查证据和预算，缺失的本地资料不能由远方格点补齐。
    if tool == "forecast" and e.level == Level.UNKNOWN and (a.low is None or b.low is None):
        pending = [x for x in pending if x != "direction"]
    return {
        "answers": [*s["answers"], msg],
        "todo": pending if len(steps) < 3 else [],
        "steps": steps,
        "nearby_names": names,
    }
