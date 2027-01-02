"""拍摄助手的只读预报工具。只使用当前页面的快照，不请求外部天气服务。"""

from datetime import date, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field

from app.domain.astronomy import TZ, Period
from app.domain.forecast import VERSION, Event, Layers, Snapshot, WeatherModel, display_vividness
from app.domain.places import LABELS


# 这三个字段交给模型填写。快照由后端提供，不能通过工具参数更换城市或快照。
class ForecastArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    day: date = Field(description="北京时间的预报日期，格式 YYYY-MM-DD，仅限今天或明天")
    period: Period = Field(description="morning 表示朝霞，evening 表示晚霞")
    forecast_model: WeatherModel = Field(description="预报模式，用户未指定时填写页面所选模式")


class SnapshotExpired(ValueError):
    """快照无效，页面需要重新加载预报。"""


class SceneUnavailable(ValueError):
    """快照存在，但所选日期或场次不可用。"""


# 聊天入口和工具共用场次校验。快照和页面均只开放今天和明天。
def select_event(snap: Snapshot | None, day: date, period: Period) -> Event:
    now = datetime.now(TZ)
    if (
        not snap
        or not snap.events
        or snap.city not in LABELS
        or snap.events[0].version != VERSION
        or snap.events[0].day != now.date()
        or (snap.stale_until is not None and now >= snap.stale_until)
    ):
        raise SnapshotExpired("预报已过期，请刷新预报。")

    if day not in (now.date(), now.date() + timedelta(days=1)):
        raise SceneUnavailable("仅提供今天和明天的预报。")

    event = next((e for e in snap.events if e.day == day and e.period == period), None)
    if event is None or event.end <= now:
        raise SceneUnavailable("该场次不存在或已结束，请重新选择。")
    return event


# 只返回回答需要的字段。太阳时刻按分钟展示，云量取页面对应的预报整点。
def get_forecast(snap: Snapshot, args: ForecastArgs) -> dict:
    event = select_event(snap, args.day, args.period)
    layers = event.models.get(args.forecast_model, Layers())
    outlook = event.outlooks[args.forecast_model]
    index = outlook.vividness_index
    solar_key = "sunrise" if args.period == "morning" else "sunset"
    # 只标记本场实际沿用的字段，字段名称和工具返回值一致。云量与风速整批更新。
    field_names = {
        "precipitation_code": "precipitation_type",
        "precipitation_probability": "precipitation_probability_pct",
        "pm2_5": "pm2_5_ug_m3",
    }
    carried = {
        field_names.get(key, key): stamp.isoformat(timespec="minutes")
        for key, stamp in event.carried_at.items()
    }
    stale = {"air" if key in ("aod", "pm2_5") else "surface" for key in event.carried_at}
    if "cloud" in snap.stale_sources:
        stale.add("cloud")
    return {
        "city": LABELS[snap.city],
        "day": args.day.isoformat(),
        "period": args.period,
        "forecast_model": args.forecast_model,
        "stale_sources": sorted(stale),
        "source_fetched_at": {
            name: stamp.isoformat(timespec="minutes")
            for name, stamp in snap.source_times().items()
            if stamp is not None
        },
        "carried_at": carried,
        solar_key: event.solar.isoformat(timespec="minutes"),
        "solar_azimuth_deg": event.bearing,
        "shooting_window": [t.isoformat(timespec="minutes") for t in event.light.shooting_window],
        "blue_hour": [t.isoformat(timespec="minutes") for t in event.light.blue],
        "golden_hour": [t.isoformat(timespec="minutes") for t in event.light.golden],
        "valid_at": event.valid_at.isoformat(timespec="minutes"),
        "cloud_cover_pct": {"low": layers.low, "mid": layers.mid, "high": layers.high},
        "wind_mps": layers.wind,
        "visibility_m": event.surface.visibility_m,
        "fog": event.surface.fog,
        "pm2_5_ug_m3": event.surface.pm2_5,
        "precipitation_probability_pct": event.surface.precipitation_probability,
        "precipitation_type": event.surface.precipitation_type,
        "precipitation_end": event.precipitation_end.isoformat(timespec="minutes"),
        "shooting": outlook.shooting.model_dump(),
        "aod": event.aod,
        # 与页面共用 0～100 的指数换算。0 是有效读数，缺测才返回 null。
        "glow_index": display_vividness(index) if index is not None else None,
        "glow_label": outlook.vividness_short,
        "provisional": outlook.provisional,
    }


# 步骤描述取自实际查询结果，避免模型编造查数过程。
def forecast_detail(data: dict) -> str:
    period = "朝霞" if data["period"] == "morning" else "晚霞"
    return f"{data['city']} {data['day']} {period} · {data['forecast_model']}"
