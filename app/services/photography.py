"""区分摄影操作与天气判断。题材提示只用于路由和排除错引，正文来自检索或模型。"""

import re
import unicodedata

FILTER = re.compile(r"(?<![a-z])nd(?![a-z])|减光|中性密度|中灰镜|灰镜", re.I)
SUPPORT = re.compile("三[脚角]架|脚架|架子|手持|防抖|机震|手抖|拍糊|拍不稳")
LONG_EXPOSURE = re.compile("慢门|长曝|拉丝|车轨|水面.*平滑")
TECHNIQUE = re.compile(
    r"镜头|滤镜|偏振|相机|手机拍|焦距|广角|长焦|光圈|快门|感光度|曝光|白平衡|"
    r"对焦|构图|器材|机身|拍摄参数|怎么拍|如何拍|拍法|拍摄技巧|人像|景深|虚化|ISO(?=\s*\d|\b)|CPL",
    re.I,
)
# 只补全省略对象的短问句，不能把“路由器参数怎么设置”等带明确对象的问题改成摄影。
PARAMETER_QUERY = re.compile(
    r"(?:那|所以|请问|请教一下)?(?:这场|这种情况|这个时候|这时候|现在)?"
    r"(?:拍摄|相机|曝光)?参数(?:应该|该|要|一般|具体)?"
    r"(?:(?:怎么|如何|咋)(?:设置|设定|设|调整|调|选|配|搭配|弄|给|控制)(?:比较好|合适|为好)?"
    r"|设置|建议|推荐|用多少|多少合适|呢)?[呢呀啊吗吧？?！!。]*"
)
FOLLOW = re.compile(
    r"^(那|所以)?(它|这个)?(不带|没带|没有|不用|需要|用几档|几档|多少档|怎么用|"
    r"能拍|怎么选|怎么办|为什么|为啥|要带|可以不带|可不可以不带|有必要)(怎么办|怎么拍|可以|行|能拍)?[吗呢啊呀？?！!。]*$"
)
SHOPPING = re.compile("型号|品牌|哪款|预算|想换|购买|多少钱|哪家|网购")
PRACTICE_IDS = {"WX-19", "WX-20"}

# 只放行带参数标记的数字。匹配到的部分仅用于校验，不改写用户看到的原文。
RANGE = r"\s*(?:[-–—~至到])\s*"
F_STOP = r"\d{1,2}(?:\.\d{1,2})?"
F_PREFIX = r"(?:f\s*/?\s*|光圈\s*)"
SHUTTER = r"(?:1/[1-9]\d{0,4}|\d{1,3}(?:\.\d+)?)"
CAMERA_SETTING = re.compile(
    rf"(?<![a-z0-9.])(?:"
    rf"{F_PREFIX}{F_STOP}(?:{RANGE}{F_PREFIX}?{F_STOP})?"
    rf"|ISO\s*\d{{2,6}}(?:{RANGE}(?:ISO\s*)?\d{{2,6}})?"
    rf"|\d{{1,4}}(?:{RANGE}\d{{1,4}})?\s*(?:mm|毫米)"
    rf"|{SHUTTER}(?:{RANGE}{SHUTTER})?\s*(?:秒|s)"
    r"|(?:快门\s*(?:用|设为)?\s*1/[1-9]\d{0,4}|1/(?:3[2-9]|[4-9]\d|[1-9]\d{2,4}))"
    r"|[+−-]?(?:\d(?:\.\d+)?|[12]/3)\s*(?:EV|档)"
    r"|\d{4,5}\s*K|ND\s*\d{1,5}"
    r")(?![a-z0-9]|\.\d)",
    re.I,
)


def without_settings(text: str) -> str:
    return CAMERA_SETTING.sub(" ", unicodedata.normalize("NFKC", text))


def parameter_query(text: str) -> bool:
    return bool(PARAMETER_QUERY.fullmatch(re.sub(r"[，,\s]", "", text)))


def shooting_question(text: str) -> bool:
    return parameter_query(text) or any(
        p.search(text) for p in (FILTER, SUPPORT, LONG_EXPOSURE, TECHNIQUE, CAMERA_SETTING)
    )


def relevant_practice(card_id: str, query: str) -> bool:
    """使用方法的资料不能支持型号选购，也不能仅凭共同题材引用。"""
    if card_id not in PRACTICE_IDS:
        return True
    if SHOPPING.search(query):
        return False
    cue = FILTER if card_id == "WX-19" else SUPPORT
    return bool(cue.search(query) or LONG_EXPOSURE.search(query))


def supporting_tools(question: str, actions: list[str]) -> list[str]:
    """只在用户同时追问气象指标时附上服务端读数。"""
    checks = {
        "time": "几点|时段|方位",
        "wind": "风速|风多大|风大吗",
        "surface": "能见度|雾|下雨|降水|PM2",
        "forecast": "云量|晚霞质量|朝霞质量|值得去",
    }
    return [t for t in actions if t in checks and re.search(checks[t], question, re.I)][:2]


def validated_advice(text: str, question: str) -> str:
    """按完整句校验拍摄建议。过滤后仍须回应用户问到的器材。"""
    if re.search(r"https?://|www\.|[<>]", unicodedata.normalize("NFKC", text), re.I):
        return ""
    sentences = re.split(r"(?<=[。！？])", text)
    text = "".join(
        sentence
        for sentence in sentences
        if not re.search(
            r"预报显示|云量预报|降水量|雨量|GFS|ECMWF|%|一定会|保证|必然会|\d",
            without_settings(sentence),
            re.I,
        )
    ).strip()
    if FILTER.search(question) and not re.search("减光|滤镜|ND|镜片", text, re.I):
        return ""
    if SUPPORT.search(question) and not re.search(
        "脚架|架子|架稳|手持|防抖|支撑|固定相机|稳住", text
    ):
        return ""
    return text
