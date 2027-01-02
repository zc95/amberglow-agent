"""纯领域逻辑。所有时刻均按拍摄地点解释，规则版本随报告持久化。"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from itertools import pairwise
from typing import Literal

from astral import Observer
from astral.sun import azimuth, sunrise, sunset
from pydantic import BaseModel, Field, PrivateAttr, computed_field, model_serializer

from app.domain.astronomy import TZ, Period, PhotoLight, photo_light
from app.domain.places import CITIES

# 快照读取时会比对这个版本。评分含义改变时应同步检查旧快照是否仍可复用。
VERSION = "vividness-5"
FALLBACK_LIMIT = timedelta(hours=2)
LOW_CLOUD_GAP = 15
FAINT_VIVIDNESS_LIMIT = 0.05
STRONG_VIVIDNESS_LIMIT = 0.8
MODELS = {"GFS": "gfs_global", "ECMWF": "ecmwf_ifs025"}
WeatherModel = Literal["ECMWF", "GFS"]

# 正北为 0°，顺时针每 22.5° 一个方向。靠近 360° 的角度要绕回正北。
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


class PlaceGlow(BaseModel):
    location: tuple[float, float]
    glow: dict[str, float | None]


class Frame(BaseModel):
    places: dict[str, PlaceGlow] = Field(default_factory=dict)
    size: int
    center: tuple[float, float]
    location: tuple[float, float] | None = None
    cloud_at: datetime | None
    air_at: datetime | None
    glow: dict[str, list[float | None]] = Field(default_factory=dict)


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
    vividness_short: str | None
    provisional: bool
    shooting: ShootingAdvice


class VividnessBand(BaseModel, frozen=True):
    """lower 是原始值下限，percent 沿用快照字段名，表示 0～100 的展示指数下限。"""

    lower: float
    percent: int
    label: str
    short_label: str


# 按下限递增。只在简称不同的档位单独填写，避免同一文案分两处维护。
VIVIDNESS_BANDS = tuple(
    VividnessBand(lower=lower, percent=percent, label=label, short_label=short or label)
    for lower, percent, label, short in (
        (0, 0, "很低", None),
        (0.001, 1, "微微烧", None),
        (FAINT_VIVIDNESS_LIMIT, 20, "小烧", None),
        (0.2, 40, "小烧到中等烧", "小到中烧"),
        (0.4, 50, "中等烧", None),
        (0.6, 60, "中等烧到大烧", "中到大烧"),
        (STRONG_VIVIDNESS_LIMIT, 70, "大烧", None),
        (1, 80, "典型大烧", None),
        (1.5, 90, "优质大烧", None),
        (2, 95, "世纪大烧", None),
    )
)


# 原始指数保留三位用于地图插值。展示指数在档内按千分位做整数除法，避免浮点误差跨档。
def display_vividness(index: float) -> int:
    units = round(index * 1000)
    for start, end in pairwise(VIVIDNESS_BANDS):
        left, right = round(start.lower * 1000), round(end.lower * 1000)
        if units < right:
            return start.percent + (units - left) * (end.percent - start.percent) // (right - left)
    last = VIVIDNESS_BANDS[-1]
    left = round(last.lower * 1000)
    return last.percent + (units - left) * (100 - last.percent) // (2500 - left)


# 按原始指数选择全称或地图所用的简称。
def vividness_label(n: float | None, *, short: bool = False) -> str | None:
    """按展示精度的指数 n 选档；short 控制是否返回紧凑布局用的简称。"""
    if n is not None:
        for band in reversed(VIVIDNESS_BANDS):
            if n >= band.lower:
                return band.short_label if short else band.label
    return None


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
    # 各模式拍摄时段内太阳方向近、远两格的遮挡估计。随云量快照保存，更新空气数据时复用。
    sunward: dict[str, tuple[float | None, float | None]] = Field(default_factory=dict)
    # 朝太阳方向两个采样点的高云空隙代理。缺测时不能假定远处晴空。
    upper_gap: dict[str, float | None] = Field(default_factory=dict)
    # 太阳方向的远景云带只提供弱显色线索，缺测时不推断远景存在。
    horizon_cover: dict[str, float | None] = Field(default_factory=dict)
    trend: list[Hour] = Field(default_factory=list)
    aod: float | None = Field(None, ge=0, allow_inf_nan=False)
    surface: Surface = Field(default_factory=Surface)
    # 同一场次可能只有部分字段更新。沿用的字段各自保留原取数时间。
    carried_at: dict[str, datetime] = Field(default_factory=dict)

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

    # source：指定采用的预报模式。
    def for_model(self, source: WeatherModel) -> "Event":
        """仅用所选模式评级，保留另一套原始云量用于模式对比。"""
        level, reason, score = assess(self.models, source)
        return self.model_copy(
            update={"forecast_model": source, "level": level, "reason": reason, "score": score}
        )

    # 同一响应里的分档、拍摄建议和双模式对比共用原始指数。仅在临时副本上
    # 保存计算结果，后续修改读数再序列化时重新计算，不污染快照或数据库。
    _scores: dict[str, float | None] | None = PrivateAttr(default=None)

    def _scored_view(self) -> "Event":
        if self._scores is not None:
            return self
        view = self.model_copy()
        view._scores = self.vividness_by_model
        return view

    @model_serializer(mode="wrap")
    def serialize(self, handler, info):
        return handler(self if info.exclude_computed_fields else self._scored_view())

    @computed_field
    @property
    def outlooks(self) -> dict[str, ModelOutlook]:
        view = self._scored_view()
        return {
            name: ModelOutlook.model_validate(view.for_model(name), from_attributes=True)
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

    # 用相对参考整点的小时数表示窗口，城市和地图都用相同的插值坐标。
    @property
    def window_hours(self) -> tuple[float, float]:
        start, end = self.light.shooting_window
        hour = timedelta(hours=1)
        return (start - self.valid_at) / hour, (end - self.valid_at) / hour

    @property
    def ended(self) -> bool:
        return datetime.now(TZ) >= self.end

    @computed_field
    @property
    def direction(self) -> str:
        # 按显示的整数角度取最近的方位。
        return DIRECTIONS[int((self.bearing + 11.25) // 22.5) % 16]

    # 从逐时预报派生，缺资料时保留空值。
    @computed_field
    @property
    def vividness_by_model(self) -> dict[str, float | None]:
        return (
            self._scores
            if self._scores is not None
            else {name: vividness(self, name) for name in MODELS}
        )

    @computed_field
    @property
    def vividness_index(self) -> float | None:
        source = self.forecast_model or "ECMWF"
        value = self._scores[source] if self._scores is not None else vividness(self, source)
        return None if value is None else round(value, 3)

    @computed_field
    @property
    def vividness(self) -> str | None:
        return vividness_label(self.vividness_index)

    @computed_field
    @property
    def vividness_short(self) -> str | None:
        return vividness_label(self.vividness_index, short=True)

    # 零分也可以是有效估计。只有缺少必要云量、完全无法出分时才显示资料不足。
    @computed_field
    @property
    def provisional(self) -> bool:
        source = self.forecast_model or "ECMWF"
        auxiliary = (
            *self.sunward.get(source, (None, None)),
            self.upper_gap.get(source),
            self.horizon_cover.get(source),
            self.aod,
            self.surface.visibility_m,
            self.surface.fog,
            self.surface.precipitation_probability,
        )
        # 窗口之外的整点只佐证持续性，缺测时仍应提醒本场加分依据不足。
        incomplete = any(visible_cover(hour.models.get(source)) is None for hour in self.trend[1:4])
        return (incomplete or None in auxiliary) and self.vividness_index is not None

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
    # 每份快照只序列化一次分档表，地图插值后可直接查表。
    @computed_field
    @property
    def vividness_bands(self) -> tuple[VividnessBand, ...]:
        return VIVIDNESS_BANDS

    id: str
    city: str
    fetched_at: datetime
    grid: tuple[float, float]
    events: list[Event]
    frames: list[Frame] = Field(default_factory=list)
    # 每个来源独立计时，缺测时不使用整份快照的更新时间代替。
    cloud_at: datetime | None = None
    surface_at: datetime | None = None
    stale_sources: list[Literal["cloud", "surface", "air"]] = Field(default_factory=list)
    reference_runs: dict[str, datetime] = Field(default_factory=dict)

    def source_times(self) -> dict[str, datetime | None]:
        """各来源最近一次取数时间，部分更新时还需核对场次的 carried_at。"""
        return {
            "cloud": self.cloud_at,
            "surface": self.surface_at,
            "air": self.frames[0].air_at if self.frames else None,
        }

    @computed_field
    @property
    def stale_at(self) -> dict[str, datetime]:
        """每个回退来源实际沿用的最早时间，供页面说明和过期判定共用。"""
        stamps = self.source_times()
        # 无法确认来源时间时立即过期。
        used = {name: stamps[name] or datetime.fromtimestamp(0, TZ) for name in self.stale_sources}
        for event in self.events:
            for field, stamp in event.carried_at.items():
                name = "air" if field in ("aod", "pm2_5") else "surface"
                if name in used:
                    used[name] = min(used[name], stamp)
        return used

    @computed_field
    @property
    def stale_until(self) -> datetime | None:
        """正常按发布批次复用的预报不设故障回退期限。"""
        used = self.stale_at
        return min(used.values()) + FALLBACK_LIMIT if used else None


# event：本次计算或回答所依据的预报场次。
# name：用于读取逐时云量的模式名称。
def vividness(event: Event, name: str) -> float | None:
    """单模式的显色潜力。复用页面逐时预报，时间索引以中间整点为零。"""
    if len(event.trend) != 5:
        return None
    return weighted_vividness(
        [hour.models.get(name) for hour in event.trend],
        window=event.window_hours,
        upper_gap=event.upper_gap.get(name),
        horizon_cover=event.horizon_cover.get(name),
        path=event.sunward.get(name, (None, None)),
        aod=event.aod,
        surface=event.surface,
    )


def obstruction(layers: Layers) -> float | None:
    """由太阳方向格点的中低云覆盖率估计遮挡风险，缺测不当成晴空。"""
    if layers.low is None or layers.mid is None:
        return None
    # 低云更易挡住近地平线的光，中云的影响还取决于云底高度，故折半。
    return max(layers.low, 0.5 * layers.mid) / 100


# 中高云可能重叠，取较大值避免重复累计，再扣除本地低云遮住的部分。
def visible_cover(layers: Layers | None) -> float | None:
    if layers is None or None in (layers.low, layers.mid, layers.high):
        return None
    return max(layers.mid, layers.high) * (100 - layers.low) / 10000


# 每段只积分落在拍摄窗口内的部分。线性插值只估计整点之间的趋势，不增加观测精度。
def window_average(values: list[float | None], window: tuple[float, float]) -> float | None:
    start, end = window
    radius = len(values) // 2
    if not -radius <= start < end <= radius:
        return None

    area = 0.0
    for hour, (left, right) in enumerate(pairwise(values), start=-radius):
        # a、b 是窗口与该小时相交的起止位置，取值在 0～1 之间。
        a, b = max(0.0, start - hour), min(1.0, end - hour)
        if a >= b:
            continue
        if left is None or right is None:
            return None
        # 线段的平均高度等于中点高度，与梯形积分等价。
        area += (left + (right - left) * (a + b) / 2) * (b - a)
    return area / (end - start)


# 云量、光路和空气资料按模式独立评分，缺测情况单独影响证据强度。
def weighted_vividness(
    samples: list[Layers | None],
    *,
    path: tuple[float | None, float | None],
    aod: float | None,
    surface: Surface,
    window: tuple[float, float] = (-1, 1),
    upper_gap: float | None = None,
    horizon_cover: float | None = None,
) -> float | None:
    """城市与地图共用的显色潜力（0～2.5），非发生概率。

    samples：以参考整点为中心、等间隔一小时的分层云量（百分数）。
    window：相对参考整点的拍摄窗口（小时），默认覆盖前后各一小时。
    upper_gap：太阳方向高云未覆盖比例，仅作为高分的附加依据。
    horizon_cover：太阳方向约 60 km 处可见中高云的窗口均值，范围 0～1。
    path：同一模式拍摄时段沿太阳方向的近、远遮挡风险（0～1）。
    aod：参考整点的 550 nm 气溶胶光学厚度，无量纲。
    surface：能见度（米）、雾和日出日落所在小时的降水概率（百分数）。

    物理背景：日出日落时，中高云可能仍受阳光照射，低云可能遮挡观察者的视线。
    参见 NOAA (2002), What Factors Contribute to the Brilliant Colors of Twilight and Sunset?
    https://www.atms.unca.edu/cgodfrey/cimms/html/metr2603/colors_sunset.htm

    适用边界：深圳晚霞观测研究还发现能见度、气溶胶光学厚度等与火烧云有关。
    A New Twilight Sky Color Prediction Model Based on Machine Learning Methods (2026)
    https://doi.org/10.1175/JAMC-D-25-0206.1

    文献只支持考虑这些因素。以下权重和分档是待实拍验证的经验规则，
    无法从分层云量还原光路或云的实际颜色。
    """
    if len(samples) not in (3, 5):
        return None
    visible = [visible_cover(m) for m in samples]
    base = window_average(visible, window)
    if base is None:
        return None

    # 单侧缺测时用另一侧的遮挡风险估计，避免删掉一格就凭空多出一条光路。
    # 两侧都缺时仅保留本地基础估计，不给任何持续性加分。
    near, far = path
    if near is None or far is None:
        clearance = 1 - (near or far or 0)
    else:
        clearance = 1 - (0.55 * near + 0.45 * far)
    # AOD 在较通透范围内不扣分，超过 0.2 后非线性衰减。雾、视程和气溶胶
    # 可能反映同一次消光，取最强限制，避免多次相乘导致指数过低。
    air = 1 / (1 + 2 * max(0, (aod or 0) - 0.2) ** 2)
    if surface.visibility_m is not None:
        air = min(air, surface.visibility_m / 15000)
    if surface.fog:
        air = min(air, 0.25)
    rain = surface.precipitation_probability
    if rain is not None:
        air = min(air, 1 - 0.6 * (rain / 100) ** 2)

    # 整点孤峰不能证明整个窗口都有云。只削弱超过前后小时平均值的部分，
    # 保留短暂显色机会。平稳云况、缺少相邻时次时不额外扣分。
    center = len(visible) // 2
    before, current, after = visible[center - 1 : center + 2]
    if before is not None and after is not None:
        base -= 0.25 * max(0.0, base - (before + after) / 2)
    score = base * (0.25 + 0.75 * clearance) * air
    # 连续性只用相邻三个真实整点佐证，避免把一次峰值插值成持续显色。
    # 如果缺的只是窗口外的佐证时次，仍可给基础分。
    sustained = min(base, before or 0, current or 0, after or 0)

    # 资料按可用比例参与加分。缺一个空气字段只减少四分之一的加分，
    # 不会因为降水概率从 0 变成未知，就把整段加分清零。
    atmosphere = (aod, surface.visibility_m, surface.fog, rain)
    support = sum(v is not None for v in path) / len(path)
    support *= sum(v is not None for v in atmosphere) / len(atmosphere)
    # 一半奖励来自持续性，另一半要求太阳方向存在高云空隙的证据。
    # 远处满高云不等于完全挡光，因此只限制奖励，不再扣减基础项。
    reward = 0.75 * (1 + (upper_gap or 0)) * (sustained * clearance * air) ** 2
    score += support * reward

    # 光先穿过远端，再照到近端的中高云。视线还受本地低云和空气消光限制。
    # 只取两种视野中较强的一项，避免重复计数。远景单独最多支持“小烧”。
    if horizon_cover and far is not None and surface.visibility_m is not None:
        low = [None if m is None or m.low is None else m.low / 100 for m in samples]
        local_low = window_average(low, window)
        if local_low is not None:
            sight = min(1.0, surface.visibility_m / 30000)
            distant = 0.15 * horizon_cover * (1 - far) * (1 - local_low) * min(sight, air)
            score = max(score, distant)
    return min(2.5, max(0.0, score))


# 用同一场次的显示值比较分档，缺测不作零分。避免从 outlooks 反查触发递归。
def vividness_disagreement(event: Event) -> str | None:
    scores = event.vividness_by_model
    if scores["GFS"] is None or scores["ECMWF"] is None:
        return None
    gfs, ec = round(scores["GFS"], 3), round(scores["ECMWF"], 3)
    if max(gfs, ec) < STRONG_VIVIDNESS_LIMIT or min(gfs, ec) >= FAINT_VIVIDNESS_LIMIT:
        return None
    return f"火烧云指数分歧较大，GFS {display_vividness(gfs)}、ECMWF {display_vividness(ec)}。"


@dataclass(frozen=True)
class ShootingConditions:
    facts: list[str]
    strong: bool
    limited: bool
    wet: bool
    incomplete: bool

    @property
    def cautious(self) -> bool:
        return self.limited or self.wet


def shooting_conditions(event: Event) -> ShootingConditions:
    """收集近地限制，相关指标只触发一次提示。"""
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
    return ShootingConditions(facts, strong, fog or limited, wet, incomplete)


def shooting_tip(surface: Surface, context: ShootingConditions) -> str:
    rain = surface.precipitation_probability
    if context.strong:
        return "不建议专程前往。"
    elif context.limited:
        return "远景可能受限，出发前请复查。"
    elif surface.precipitation_code in LIGHT_RAIN:
        return "若太阳方向有云隙，仍可能见霞，留意雨势。"
    elif context.wet:
        return "出发前请复查降水，做好防雨准备。"
    elif context.incomplete and len(context.facts) == 1:
        return "出发前请确认当地天气。"
    elif rain is not None and rain >= 40:
        return "留意降水变化，备好防雨罩。"
    else:
        return "远景对比度可能偏低，可多留近景。"


def shooting_label(event: Event, context: ShootingConditions) -> str:
    if context.strong:
        return "不宜出发"
    if event.level == Level.UNKNOWN:
        missing = any(None in (m.low, m.mid, m.high) for m in event.models.values())
        return "资料不足" if missing else "预报分歧"
    if event.level == Level.LOW:
        return "条件不佳"
    if context.cautious:
        return "谨慎出发"
    if event.level == Level.FAIR or context.facts:
        return "可以关注"
    return "值得期待"


def shooting_advice(event: Event) -> ShootingAdvice:
    context = shooting_conditions(event)
    surface = event.surface
    fog = surface.fog is True
    strong = context.strong
    facts = context.facts
    # 两套模式可能都报零低云，却对中高云给出相反预报。切换模式保留各自指数，
    # 但共用分歧提示。雷暴、强降水等风险仍优先显示，不被分歧提示冲掉。
    conditions = "，".join(facts[:3]) + "。" if facts else ""
    if event.forecast_model and event.vividness_index is None:
        return ShootingAdvice(
            label="不宜出发" if strong else "资料不足",
            conditions=conditions,
            summary=conditions + "拍摄时段云量资料不全，暂时无法判断霞色。",
        )
    disagreement = vividness_disagreement(event)
    if disagreement:
        label = "不宜出发" if strong else "谨慎出发" if context.cautious else "预报分歧"
        return ShootingAdvice(
            label=label,
            conditions=conditions,
            summary=conditions + disagreement + "出发前请复查云况。",
        )
    label = shooting_label(event, context)
    # 微微烧及以下优先说明显色预期，避免把近地限制写成已有霞光的遮挡原因。
    if event.level == Level.LOW:
        index = event.vividness_index
        if index is not None and index < FAINT_VIVIDNESS_LIMIT:
            warning = (
                f"预报有{surface.precipitation_type}，" if strong else ("预计有雾，" if fog else "")
            )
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
                summary="两套预报对低云量有分歧，ECMWF 显色潜力偏低。"
                + ("预计有雾，" if fog else "")
                + "建议就近观察，不必专程前往。",
            )

    if not facts:
        return ShootingAdvice(label=label, conditions="", summary=event.reason)

    tip = shooting_tip(surface, context)
    # 卡片只展示主要限制，完整读数保留在评估详情中。
    cloud = (
        "两套预报对低云覆盖的判断相差较大"
        if label == "预报分歧"
        else event.reason.partition("。")[0]
    )
    summary = cloud + "。" + conditions + tip
    return ShootingAdvice(label=label, conditions=conditions, summary=summary)


# models：按模式名索引的分层云量和风速。
# source：指定模式，省略时额外检查两套预报的分歧。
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
    # 单模式只看本套云量。比较两套时，采用较多的低云和较少的中高云作为保守估计。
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


# city：地点目录中已校验的城市或区县查询键。
# day：拍摄地点采用的北京时间日期。
# period：morning 取日出一侧，evening 取日落一侧。
def solar_event(city: str, day: date, period: Period) -> Event:
    obs = Observer(*CITIES[city])
    morning = period == "morning"
    t = (sunrise if morning else sunset)(obs, day, tzinfo=TZ).replace(microsecond=0)
    angle = round(azimuth(obs, t)) % 360
    # 日出日落使用天文时刻，逐时预报则对齐最近整点，两者在界面上可能相差半小时。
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
