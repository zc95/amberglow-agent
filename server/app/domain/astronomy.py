"""按拍摄地点和日期计算光线时段与月亮位置。"""

from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from typing import Literal
from zoneinfo import ZoneInfo

from astral import Observer, moon
from astral.sun import elevation, noon
from pydantic import BaseModel, Field

from app.domain.places import CITIES

TZ = ZoneInfo("Asia/Shanghai")
Period = Literal["morning", "evening"]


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


# city：地点目录中已校验的城市或区县查询键。
# day：拍摄地点采用的北京时间日期。
# period：morning 取日出一侧，evening 取日落一侧。
# solar：本场日出或日落的带时区时间。
@lru_cache(maxsize=512)
def photo_light(city: str, day: date, period: Period, solar: datetime) -> PhotoLight:
    """按太阳中心几何高度划分摄影时段。"""
    obs = Observer(*CITIES[city])
    morning = period == "morning"
    # 在本场太阳正午与相邻太阳午夜之间求交点，避免 UTC 日期与北京时间错日。
    midday = noon(obs, day, TZ).astimezone(UTC)
    midnight = midday + timedelta(hours=-12 if morning else 12)
    minimum = elevation(obs, midnight, with_refraction=False)

    # angle：太阳中心的目标几何高度角，地平线以下为负度数。
    def crossing(angle: int) -> datetime:
        if minimum > angle:
            raise ValueError("太阳未下沉至该高度")
        low, high = midnight, midday
        # 早晚两侧太阳高度变化方向相反。用高度区分区间端点，按时间差的绝对值判断收敛。
        while abs((high - low).total_seconds()) > 1:
            t = low + (high - low) / 2
            if elevation(obs, t, with_refraction=False) < angle:
                low = t
            else:
                high = t
        return high.astimezone(TZ).replace(microsecond=0)

    # a：太阳高度较低时的交点时刻。
    # b：太阳高度较高时的交点时刻。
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
