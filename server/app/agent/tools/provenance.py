"""说明本站数据链路。历史只用于确定追问对象，不采用历史回答中的数字。"""

import re

from app.agent.memory import Turn
from app.domain.forecast import Event

_SOURCE = re.compile(
    r"数据源|数据.{0,6}(?:哪|来源|出处|怎么来|怎么获取)|(?:预报|预测|指数|云图|鲜艳度).{0,4}(?:来源|从哪|来自哪)"
    r"|(?:数据|预报|预测|指数|插值|鲜艳度).{0,6}(?:准确率|准不准|准吗|靠谱|可信|可靠)"
)
_SHORT = re.compile(
    r"(?:那|这|这个|这些|你说的)*(?:靠谱吗|可靠吗|可信吗|准吗|准不准|准确吗|准确率多少|来源呢|从哪来的)[？?！!。]*"
)
_AIR = re.compile(r"AOD|气溶胶|PM2|细颗粒物", re.I)
_SURFACE = re.compile("能见度|降水|雨雾|雾预报")
_SOLAR = re.compile("日落时间|日出时间|金色时刻|蓝调时刻|太阳方位")
_MAP = re.compile("周边|附近城市|邻市|隔壁|地图|插值|其他城市")


# q：当前问题文本。
# history：通过场次与模式校验的近期问答摘要。
def source_request(q: str, history: list[Turn]) -> bool:
    # 只对本站数据的明确问法走快捷路径，其他领域和复杂问法留给语义路由。
    if _SOURCE.search(q) and re.search(
        r"^(?:那|这|你|咱们|本站|平台|数据)|预报|云量|晚霞|朝霞|鲜艳度|插值|气象|天气|AOD|PM2|气溶胶|能见度|太阳方位|日[出落]时间",
        q,
        re.I,
    ):
        return True
    if not _SHORT.fullmatch(q) or not history:
        return False
    last = history[-1]
    return bool(
        (last.topic and last.topic.nearby_names)
        or re.search(
            r"预报|霞|鲜艳度|云量|数据|地图|气溶胶|AOD|PM2|能见度|降水|太阳方位|日[出落]时间",
            last.question,
            re.I,
        )
    )


# event：本次计算或回答所依据的预报场次。
# q：当前问题文本。
# history：通过场次与模式校验的近期问答摘要。
def provenance(event: Event, q: str, history: list[Turn]) -> str:
    # “靠谱吗”缺少明确对象时，结合上一轮区分区域插值、空气质量和本地云量。
    subject = q
    if not any(pattern.search(q) for pattern in (_AIR, _SURFACE, _SOLAR, _MAP)) and not re.search(
        "本地|本市|当前城市|主卡", q
    ):
        if history:
            last = history[-1]
            subject = "周边" if last.topic and last.topic.nearby_names else last.question
    if _AIR.search(subject):
        return "AOD 和 PM2.5 来自 Open-Meteo 提供的 CAMS Global 预报。前者反映整层大气的气溶胶光学厚度，后者反映近地颗粒物浓度。两者都不能代替机位实测，也不能单独判断霞光强弱。"
    if _SURFACE.search(subject):
        return "能见度、降水概率和雾的判断来自 Open-Meteo 的组合预报，雾按天气代码识别。局地阵雨和雾可能只影响部分区域，临近拍摄时建议再看当地观测。"
    if _SOLAR.search(subject):
        return "本站用 Astral 按地点坐标和日期计算太阳位置与日出日落时刻，金色和蓝调时段按太阳高度角划分。山体、楼群遮挡会影响实际见到太阳的时间。"
    model = "NCEP GFS" if event.forecast_model == "GFS" else "ECMWF IFS"
    if _MAP.search(subject):
        return f"周边城市的数值适合比较区域趋势，不能保证具体机位有霞。本站通过 Open-Meteo 获取 {model} 的分层云量，计算鲜艳度，再用 7×7 格点插值估算各城市的数值。格点南北相隔约 55 公里，可能漏掉局地低云。鲜艳度不代表出现概率，目前缺少实拍验证。出发前建议切换到目标城市复查。"
    return f"本场通过 Open-Meteo 获取 {model} 的分层云量。本站按拍摄前后三个时次的中高云量和低云遮挡估算鲜艳度。该指数反映显色潜力，不能当作发生概率。目前没有足够实拍样本给出准确率，建议对照另一套模式和临近云况。"
