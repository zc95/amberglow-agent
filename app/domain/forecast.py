"""纯领域逻辑。所有时刻均按拍摄地点解释，规则版本随报告持久化。"""

from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from functools import lru_cache
from typing import Literal
from zoneinfo import ZoneInfo

from astral import Observer, moon
from astral.sun import azimuth, elevation, noon, sunrise, sunset
from pydantic import BaseModel, Field, computed_field

from app.domain.places import CITIES

TZ = ZoneInfo("Asia/Shanghai")
VERSION = "layers-1"
LOW_CLOUD_GAP = 15
FAINT_VIVIDNESS_LIMIT = 0.05
MODELS = {"GFS": "gfs_global", "ECMWF": "ecmwf_ifs025"}
WeatherModel = Literal["ECMWF", "GFS"]
Period = Literal["morning", "evening"]
DIRECTIONS = (
    "北",
    "东北偏北",
    "东北",
    "东北偏东",
    "东",
    "东南偏东",
    "东南",
    "东南偏南",
    "南",
    "西南偏南",
    "西南",
    "西南偏西",
    "西",
    "西北偏西",
    "西北",
    "西北偏北",
)


class Level(StrEnum):
    GOOD = "较有利"
    FAIR = "一般"
    LOW = "较不利"
    UNKNOWN = "待确认"


class Layers(BaseModel):
    low: float | None = Field(None, ge=0, le=100)
    mid: float | None = Field(None, ge=0, le=100)
    high: float | None = Field(None, ge=0, le=100)
    wind: float | None = Field(None, ge=0)


class Hour(BaseModel):
    time: datetime
    models: dict[str, Layers]


class Frame(BaseModel):
    size: int
    center: tuple[float, float]
    location: tuple[float, float] | None = None
    cloud_at: datetime | None
    air_at: datetime | None
    aod: list[float | None]
    fire: list[int | None]
    glow: dict[str, list[float | None]] = Field(default_factory=dict)
    clouds: dict[str, dict[str, list[float | None]]]


# Open-Meteo 逐小时天气代码。只保留与降水有关的类别，不把降水概率换算为强度。
PRECIPITATION_TYPES = {
    51: "毛毛雨",
    53: "毛毛雨",
    55: "毛毛雨",
    56: "冻毛毛雨",
    57: "冻毛毛雨",
    61: "小雨",
    63: "中雨",
    65: "大雨",
    66: "冻雨",
    67: "冻雨",
    71: "小雪",
    73: "中雪",
    75: "大雪",
    77: "米雪",
    80: "小阵雨",
    81: "中阵雨",
    82: "强阵雨",
    85: "阵雪",
    86: "强阵雪",
    95: "雷暴",
    96: "雷暴伴冰雹",
    97: "强雷暴",
    99: "雷暴伴冰雹",
}
STRONG_WEATHER = {56, 57, 65, 66, 67, 75, 82, 86, 95, 96, 97, 99}
LIGHT_RAIN = {51, 53, 55, 61, 80}


class Surface(BaseModel):
    """城市参考点的近地预报，独立于云层评分。"""

    pm2_5: float | None = Field(None, ge=0, allow_inf_nan=False)
    visibility_m: float | None = Field(None, ge=0, allow_inf_nan=False)
    fog: bool | None = None
    precipitation_probability: int | None = Field(None, ge=0, le=100)
    precipitation_code: int | None = None

    @computed_field
    @property
    def precipitation_type(self) -> str | None:
        return PRECIPITATION_TYPES.get(self.precipitation_code)


class ShootingAdvice(BaseModel):
    """拍摄建议与云层评分分开，所有文字均可从同一份快照重算。"""

    label: str
    conditions: str
    summary: str


class ModelOutlook(BaseModel):
    level: Level
    reason: str
    score: int | None
    vividness_index: float | None
    vividness: str | None
    shooting: ShootingAdvice


class PhotoLight(BaseModel, frozen=True):
    shooting_window: tuple[datetime, datetime] = Field(exclude=True)
    golden: tuple[datetime, datetime]
    blue: tuple[datetime, datetime]
    civil: tuple[datetime, datetime]
    moon_times_available: bool
    moonrise: datetime | None
    moonset: datetime | None
    moon_altitude: float
    moon_bearing: int


@lru_cache(maxsize=512)
def photo_light(city: str, day: date, period: Period, solar: datetime) -> PhotoLight:
    """按太阳中心几何高度划分摄影时段。"""
    obs = Observer(*CITIES[city])
    morning = period == "morning"
    # 在本场太阳正午与相邻太阳午夜之间求交点，避免 UTC 日期与北京时间错日。
    midday = noon(obs, day, TZ).astimezone(UTC)
    midnight = midday + timedelta(hours=-12 if morning else 12)
    minimum = elevation(obs, midnight, with_refraction=False)

    def crossing(angle: int) -> datetime:
        if minimum > angle:
            raise ValueError("太阳未下沉至该高度")
        low, high = midnight, midday
        while abs((high - low).total_seconds()) > 1:
            t = low + (high - low) / 2
            if elevation(obs, t, with_refraction=False) < angle:
                low = t
            else:
                high = t
        return high.astimezone(TZ).replace(microsecond=0)

    def span(a: datetime, b: datetime) -> tuple[datetime, datetime]:
        return (a, b) if morning else (b, a)

    # 北京时间的一天跨两个 UTC 日期。筛选本地日期，避免午夜附近错取次日月升。
    rise = setting = None
    moon_times_available = True
    for utc_day in (day - timedelta(days=1), day):
        try:
            r, s = moon.riseset(utc_day, obs)
        except (ValueError, ArithmeticError):
            # Astral 在 UTC 午夜附近可能舍入到 24:00，不能因此中断整场预报。
            moon_times_available = False
            continue
        if r and r.astimezone(TZ).date() == day:
            rise = r.astimezone(TZ)
        if s and s.astimezone(TZ).date() == day:
            setting = s.astimezone(TZ)
    blue_edge, warm_edge = crossing(-6), crossing(-4)
    return PhotoLight(
        # 以低角度阳光到民用晨昏界限为参考，非霞光持续时间。
        shooting_window=span(blue_edge, crossing(2)),
        golden=span(warm_edge, crossing(6)),
        blue=span(blue_edge, warm_edge),
        civil=span(blue_edge, solar),
        moon_times_available=moon_times_available,
        moonrise=rise,
        moonset=setting,
        moon_altitude=round(moon.elevation(obs, solar.astimezone(UTC)), 1),
        moon_bearing=round(moon.azimuth(obs, solar.astimezone(UTC))) % 360,
    )


def vividness_label(n: float | None) -> str | None:
    if n is None:
        return None
    if n < 0.01:
        return "显色潜力很低"
    for limit, name in [
        (FAINT_VIVIDNESS_LIMIT, "微烧"),
        (0.2, "小烧"),
        (0.4, "小到中烧"),
        (0.6, "中烧"),
        (0.8, "中到大烧"),
    ]:
        if n < limit:
            return name
    return "大烧"


class Event(BaseModel):
    forecast_model: WeatherModel | None = None
    city: str
    day: date
    period: Period
    solar: datetime
    valid_at: datetime
    bearing: int
    models: dict[str, Layers]
    level: Level
    reason: str
    score: int | None
    version: str = VERSION
    trend: list[Hour] = Field(default_factory=list)
    aod: float | None = Field(None, ge=0)
    sunward_pm2_5: float | None = Field(None, ge=0, allow_inf_nan=False)
    surface: Surface = Field(default_factory=Surface)

    @computed_field
    @property
    def light(self) -> PhotoLight:
        return photo_light(self.city, self.day, self.period, self.solar)

    # 从天文数据派生，读取历史天气快照也按当前规则计算。
    @computed_field
    @property
    def start(self) -> datetime:
        return self.light.shooting_window[0]

    @computed_field
    @property
    def end(self) -> datetime:
        return self.light.shooting_window[1]

    def for_model(self, source: WeatherModel) -> "Event":
        """仅用所选模式评级，保留另一套原始云量供助手交叉核对。"""
        level, reason, score = assess(self.models, source)
        return self.model_copy(
            update={"forecast_model": source, "level": level, "reason": reason, "score": score}
        )

    @computed_field
    @property
    def outlooks(self) -> dict[str, ModelOutlook]:
        return {
            name: ModelOutlook.model_validate(self.for_model(name), from_attributes=True)
            for name in MODELS
        }

    @computed_field
    @property
    def shooting(self) -> ShootingAdvice:
        return shooting_advice(self)

    @computed_field
    @property
    def precipitation_end(self) -> datetime:
        # Open-Meteo 的概率以结束整点标记，取覆盖日出或日落的小时。
        return (self.solar + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)

    @property
    def ended(self) -> bool:
        return datetime.now(TZ) >= self.end

    @computed_field
    @property
    def direction(self) -> str:
        # 按显示的整数角度取最近的方位，读取旧快照时也重新派生。
        return DIRECTIONS[int((self.bearing + 11.25) // 22.5) % 16]

    # 从快照里的逐时预报派生，旧快照缺资料时保留空值。
    @computed_field
    @property
    def vividness_by_model(self) -> dict[str, float | None]:
        return {name: vividness(self, name) for name in MODELS}

    @computed_field
    @property
    def vividness_index(self) -> float | None:
        value = vividness(self, self.forecast_model or "ECMWF")
        return None if value is None else round(value, 3)

    @computed_field
    @property
    def vividness(self) -> str | None:
        return vividness_label(self.vividness_index)

    @computed_field
    @property
    def aod_label(self) -> str | None:
        if self.aod is None:
            return None
        for limit, name in [
            (0.1, "极通透"),
            (0.2, "通透"),
            (0.3, "较通透"),
            (0.5, "通透度一般"),
            (0.8, "偏浑浊"),
        ]:
            if self.aod < limit:
                return name
        return "浑浊"


class Snapshot(BaseModel):
    id: str
    city: str
    fetched_at: datetime
    grid: tuple[float, float]
    events: list[Event]
    frames: list[Frame] = Field(default_factory=list)
    # 旧快照缺少来源时间时，云量按旧版整份快照的抓取时间判断。
    cloud_at: datetime | None = None
    surface_at: datetime | None = None
    reference_runs: dict[str, datetime] = Field(default_factory=dict)


def vividness(event: Event, name: str) -> float | None:
    """单模式的显色潜力，按三个时次加权后归一化。"""
    if len(event.trend) != 5:
        return None
    return weighted_vividness([hour.models.get(name) for hour in event.trend[1:4]])


def weighted_vividness(samples: list[Layers | None]) -> float | None:
    """区域图和城市读数共用同一时窗、缺测约束和权重。"""
    total = 0.0
    for m, weight in zip(samples, (1, 2, 1), strict=True):
        if m is None or None in (m.low, m.mid, m.high):
            return None
        total += weight * max(m.high, m.mid) * (100 - m.low)
    return total / 40000


def shooting_advice(event: Event) -> ShootingAdvice:
    """本站的远景拍摄经验线。视程、雾和颗粒物可能相关，按最强限制提示一次。"""
    surface = event.surface
    visibility = surface.visibility_m
    rain = surface.precipitation_probability
    fog = surface.fog is True
    limited = visibility is not None and visibility < 5000
    strong = surface.precipitation_code in STRONG_WEATHER
    wet = (rain is not None and rain >= 60) or surface.precipitation_code in (63, 73, 81, 85)
    facts = []
    if surface.precipitation_type:
        facts.append(f"该小时预报有{surface.precipitation_type}")
    if fog:
        facts.append("预计有雾")
    if visibility is not None and visibility < 10000:
        distance = f"{visibility:.0f} m" if visibility < 1000 else f"{visibility / 1000:.1f} km"
        facts.append(f"能见度约 {distance}")
    if rain is not None and rain >= 40:
        facts.append(f"降水概率 {rain}%")
    if event.aod is not None and event.aod >= 0.5:
        facts.append(f"AOD {event.aod:.2f}")
    if surface.pm2_5 is not None and surface.pm2_5 >= 75:
        facts.append(f"PM2.5 {surface.pm2_5:.1f} μg/m³")

    # 雾、能见度和降水缺测时，不能推断为视野良好、没有降水。
    incomplete = None in (surface.fog, visibility, rain)
    if incomplete:
        facts.append("近地预报不全")
    if event.level == Level.UNKNOWN:
        missing = any(None in (m.low, m.mid, m.high) for m in event.models.values())
        label = "资料不足" if missing else "预报分歧"
    elif strong:
        label = "不宜出发"
    elif event.level == Level.LOW:
        label = "条件不佳"
    elif fog or limited or wet:
        label = "谨慎出发"
    elif event.level == Level.FAIR or facts:
        label = "可以关注"
    else:
        label = "值得期待"

    conditions = "，".join(facts[:3]) + "。" if facts else ""
    # 微烧及以下优先说明显色预期，避免把近地限制写成已有霞光的遮挡原因。
    if event.level == Level.LOW:
        index = event.vividness_index
        if index is not None and index < FAINT_VIVIDNESS_LIMIT:
            warning = f"预报有{surface.precipitation_type}，" if strong else ""
            return ShootingAdvice(
                label=label,
                conditions=conditions,
                summary=f"预计难见明显霞色，{warning}不建议专程前往。",
            )

    if label == "预报分歧" and not strong:
        index = event.vividness_index
        if index is not None and index < FAINT_VIVIDNESS_LIMIT:
            return ShootingAdvice(
                label=label,
                conditions=conditions,
                summary="两套预报对低云量有分歧，ECMWF 显色潜力偏低。建议就近观察，不必专程前往。",
            )

    if not facts:
        return ShootingAdvice(label=label, conditions="", summary=event.reason)

    if strong:
        tip = "不建议专程前往。"
    elif fog or limited:
        tip = "远景可能受限，出发前请复查。"
    elif surface.precipitation_code in LIGHT_RAIN:
        tip = "若太阳方向有云隙，仍可能见霞，留意雨势。"
    elif wet:
        tip = "出发前请复查降水，做好防雨准备。"
    elif incomplete and len(facts) == 1:
        tip = "出发前请确认当地天气。"
    elif rain is not None and rain >= 40:
        tip = "留意降水变化，备好防雨罩。"
    else:
        tip = "远景对比度可能偏低，可多留近景。"
    # 卡片只展示主要限制，完整读数保留在评估详情中。
    cloud = (
        "两套预报对低云覆盖的判断相差较大"
        if label == "预报分歧"
        else event.reason.partition("。")[0]
    )
    summary = cloud + "。" + conditions + tip
    return ShootingAdvice(label=label, conditions=conditions, summary=summary)


def assess(
    models: dict[str, Layers], source: WeatherModel | None = None
) -> tuple[Level, str, int | None]:
    """按所选模式判断。未指定时保留原来的跨模式分歧检查。"""
    layers = [models.get(name, Layers()) for name in ((source,) if source else MODELS)]
    if any(v is None for m in layers for v in (m.low, m.mid, m.high)):
        return Level.UNKNOWN, "分层云量资料不全，暂时无法判断。可先参考太阳位置与拍摄时间。", None
    if not source and abs(layers[0].low - layers[1].low) > LOW_CLOUD_GAP:
        return Level.UNKNOWN, "两套预报对低云覆盖的判断相差较大，建议临近出发时再复查。", None
    low = max(m.low for m in layers)
    upper = min(max(m.mid, m.high) for m in layers)
    score = max(0, min(100, round(50 + 2 * min(45 - low, upper - 35))))
    if low > 45:
        return (
            Level.LOW,
            "低云覆盖较多，霞色可能不明显。若专程出发，建议先观察地平线附近的云隙。",
            score,
        )
    if upper < 35:
        return Level.LOW, "中高云偏少，大片云霞的条件有限。可以试拍地平线的渐变色和剪影。", score
    if score >= 70:
        return (
            Level.GOOD,
            "低云少，中高云有利于显色。建议提前到位，选太阳方向视野开阔的机位。",
            score,
        )
    return Level.FAIR, "云层有一定显色潜力。适合就近等一等，留意太阳方向的云隙。", score


def solar_event(city: str, day: date, period: Period) -> Event:
    obs = Observer(*CITIES[city])
    morning = period == "morning"
    t = (sunrise if morning else sunset)(obs, day, tzinfo=TZ).replace(microsecond=0)
    angle = round(azimuth(obs, t)) % 360
    slot = (t + timedelta(minutes=30)).replace(minute=0, second=0)
    level, reason, score = assess({})
    return Event(
        city=city,
        day=day,
        period=period,
        solar=t,
        valid_at=slot,
        bearing=angle,
        models={name: Layers() for name in MODELS},
        level=level,
        reason=reason,
        score=score,
    )
