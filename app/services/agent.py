"""模型选择只读动作，执行器拥有地点、时间、预报数值和引用的最终决定权。"""

import asyncio
import json
import logging
import re
from datetime import timedelta
from typing import Literal, TypedDict

import httpx
from langchain_deepseek import ChatDeepSeek
from langgraph.graph import END, START, StateGraph
from langgraph.types import StreamWriter
from pydantic import BaseModel, ConfigDict, Field

from app.config import settings
from app.domain.forecast import Event, Level
from app.infra.weather import directional
from app.services.context import (
    Turn,
    explain,
    outlook,
    quality_question,
    report_question,
    scene,
    select_scene,
)
from app.services.knowledge import retrieve
from app.services.nearby import nearby, regional_request
from app.services.photography import (
    FOLLOW,
    PRACTICE_IDS,
    parameter_query,
    shooting_question,
    supporting_tools,
    validated_advice,
)
from app.services.policy import Policy, store
from app.services.provenance import provenance, source_request

log = logging.getLogger(__name__)
PARTICLES = re.compile(r"pm\s*(?:2[.．]?5|二点五)|细颗粒物|空气质量|雾霾|霾", re.I)
Tool = Literal[
    "provenance",
    "nearby",
    "surface",
    "forecast",
    "direction",
    "wind",
    "time",
    "knowledge",
    "shooting",
    "unsupported",
]
NAMES = {
    "provenance": "核对预报来源与局限",
    "nearby": "查询周边城市霞光",
    "forecast": "核对两套预报",
    "surface": "核对近地天气",
    "direction": "补查太阳方向云层",
    "time": "计算拍摄时段",
    "wind": "核对倒影风况",
    "knowledge": "核对知识卡来源",
    "shooting": "整理拍摄方法与器材建议",
    "unsupported": "检查问题范围",
}


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actions: list[Tool] = Field(min_length=1, max_length=3)
    topic: str | None = Field(None, max_length=32)
    card: str | None = None
    explanation: str | None = Field(None, max_length=160)
    focus: Literal["low", "mid", "high", "general"] = "general"


def parse_plan(raw: str, policy: Policy) -> Plan:
    """把配置中允许的摄影主题映射到同一个只读回答动作，不允许扩展工具权限。"""
    data = json.loads(raw)
    if isinstance(data, dict) and isinstance(data.get("actions"), list):
        actions = data["actions"]
        if len(actions) > 3:
            raise ValueError("最多选择三个动作")
        topics = [
            action
            for action in actions
            if isinstance(action, str) and action in policy.topics and action not in NAMES
        ]
        if topics:
            if data.get("topic") is not None and data["topic"] not in topics:
                raise ValueError("摄影主题与动作不一致")
            # 同时咨询器材和拍法时，两者共用一个回答动作。未知动作仍交给 Plan 拒绝。
            data["topic"] = data.get("topic") or topics[0]
            data["actions"] = [
                "shooting",
                *(a for a in actions if a not in topics and a != "shooting"),
            ]
        if data.get("focus") is None:
            data.pop("focus", None)
    return Plan.model_validate(data)


class State(TypedDict, total=False):
    question: str
    history: list[Turn]
    scene_issue: str
    event: Event
    client: httpx.AsyncClient
    todo: list[Tool]
    card: dict | None
    explanation: str | None
    mode: str
    focus: str
    answers: list[str]
    tokens: int
    nearby_names: list[str]
    steps: list[str]


def rules(q: str) -> Plan:
    if PARTICLES.search(q):
        if re.search("光路|挡光|遮挡", q):
            return Plan(actions=["surface", "direction"])
        return Plan(actions=["surface"])
    if re.search("aod|气溶胶|霞光指数|鲜艳度|蓝调|水晶天|卫星云图|什么是|原理|怎么形成", q, re.I):
        return Plan(actions=["knowledge"])
    if re.search("能见度|雨势|[大中小阵下有]雨|降水|降雨|雾|霾|带伞", q):
        return Plan(actions=["surface"])
    if re.search("倒影|湖面|风速", q):
        return Plan(actions=["wind"])
    if re.search("几点|时段|时间|方位|朝哪", q):
        return Plan(actions=["time"])
    if re.search("光路|西边|东边|方向|遮挡|复查", q):
        return Plan(actions=["forecast", "direction"])
    if re.search("为什么会|低云为什么", q):
        return Plan(actions=["knowledge"])
    if re.search("拍摄条件|预报分歧|云量|会烧|能烧|有霞|能看到霞", q):
        return Plan(actions=["forecast", "knowledge"])
    return Plan(actions=["unsupported"])


async def decide(s: State, *, writer: StreamWriter = lambda _: None):
    instructions = store.current()
    policy = instructions.policy
    event = s["event"]
    q = s["question"]
    history = s.get("history", [])
    ended = event.ended
    follow = bool(
        history
        and re.search(
            r"^(那|所以|这|它|还|是不是|有多|大吗|多大|为啥|为什么|怎么说|能拍吗|哪个)", q
        )
    )
    previous = history[-1].question if follow else ""
    gear_follow = bool(
        history
        and FOLLOW.search(q)
        and not shooting_question(q)
        and shooting_question(history[-1].question)
    )
    settings_request = parameter_query(q) and policy.allows("technique")
    practical = shooting_question(q) or gear_follow
    direct = (
        quality_question(q, event)
        or report_question(q)
        or "光板" in q
        or bool(re.search("信谁|更准|哪个准|听谁|哪个靠谱", q))
        or (follow and bool(re.search("差多少|[高中低]云", q)))
    )
    if history and re.fullmatch(r"(那)?(为啥|为什么|怎么说)[呢啊呀吗？?！!。]*", q):
        # 省略主语的追问优先结合上轮话题，不能一律解释首页标签。
        direct = False
    wind_follow = bool(
        follow
        and re.search("倒影|风速|水面", previous)
        and re.search("大吗|算大|多大|能拍|平静", q)
    )
    if practical or re.search("什么是|原理|如何形成|怎么形成|有啥区别", q):
        direct = False
    issue = s.get("scene_issue")
    if issue is None:
        _, issue = select_scene(event, [event], q, history)

    def decline(message: str, tokens: int = 0):
        return {
            "scene_issue": message,
            "todo": ["unsupported"],
            "mode": "回答范围核对",
            "answers": [],
            "steps": [],
            "tokens": tokens,
            "card": None,
        }

    # 超出快照范围时，可以讨论摄影方法，但绝不能把已选城市的天气套给另一地点。
    if issue:
        if policy.mode == "weather_only" or (
            not practical
            and re.search("霞|日出|日落|气象|天[气空]|云量|降水|风速|几点|如何$|怎么样$", q)
        ):
            return decline(issue)
        direct = False
    if not issue and source_request(q, history):
        return {
            "todo": ["provenance"],
            "mode": "预报来源说明",
            "answers": [],
            "steps": [],
            "tokens": 0,
            "card": None,
        }
    regional = not issue and regional_request(q, history)
    if regional:
        direct = False
    light_query = re.search(
        "金色时刻|黄金时刻|黄金时间|蓝调|月升|月落|月亮方位|民用晨光|民用暮光", q
    )
    if (
        light_query
        and not issue
        and (
            re.search("几点|时间|时段|何时|什么时候|多久|方位", q)
            or re.fullmatch(
                r"(?:今早|今晚|明早|明晚)?(?:蓝调时刻|金色时刻|黄金时刻|月升|月落)[？?]?", q
            )
        )
        and not re.search("什么是|为什么|怎么拍|参数|曝光", q)
    ):
        return {
            "todo": ["time"],
            "mode": "时段查询",
            "answers": [],
            "steps": [],
            "tokens": 0,
            "card": None,
        }
    if (
        not issue
        and history
        and re.fullmatch(
            r"(那|所以)?(大概|要)?几点(钟|去|到|拍|开拍|开始|日出|日落|去拍)?[呢啊呀吗？?！!。]*", q
        )
    ):
        return {
            "todo": ["time"],
            "mode": "时段查询",
            "answers": [],
            "steps": [],
            "tokens": 0,
            "card": None,
        }
    # 直接询问结论时，必须读本场数据，不能退化为单独转述知识卡。
    surface_query = re.search("能见度|雨|降水|雾|霾", q) or PARTICLES.search(q)
    if (
        direct
        and not re.search("倒影|风速|方向|几点|如何形成|原理|带伞", q)
        and (re.search("出发|专程|值得|拍摄建议|去不去|早起", q) or not surface_query)
        and not wind_follow
    ):
        return {
            "todo": ["forecast", "surface"] if surface_query else ["forecast"],
            "mode": "预报回看" if ended else "本场预报",
            "answers": [],
            "steps": [],
            "tokens": 0,
            "card": None,
        }
    # 仅在省略话题的追问中带入上轮原问题。历史回答不参与证据检索。
    query = q
    if previous and re.match(
        r"^(那|这|它|所以)?(为啥|为什么|怎么说|有影响|具体呢|还有呢|呢)[吗呢呀啊？?！!。]*$|^(那|所以)?(它|这个|跟它|和它|会影响)",
        q,
    ):
        query = f"{previous} 追问：{q}"
    if gear_follow:
        query = f"{history[-1].question} 追问：{q}"
    if query != q:
        writer({"step": "补全追问主题", "method": "rewrite", "detail": "结合上一轮问题检索"})
    if settings_request:
        query = "拍摄参数：光圈、快门和 ISO。" + q
        writer({"step": "识别拍摄参数问题", "method": "rewrite", "detail": "结合拍摄场景"})
    hits = await retrieve(query, writer)
    if not policy.allows("equipment"):
        hits = [c for c in hits if c["id"] not in PRACTICE_IDS]
    plan = None
    mode = "规则分析"
    tokens = 0
    candidates = f"召回 {len(hits)} 张候选卡" if hits else "未匹配到知识卡"
    if settings.deepseek_api_key.get_secret_value():
        # 纯摄影问题不发送气象读数，避免把场景假设描述成本场实况。
        need_report = not settings_request and (
            not practical
            or bool(
                re.search(
                    "本场|这场|预报|天气|云量|风速|风大|能见度|降水|下雨|雾|方位|几点|时段|AOD|PM2",
                    q,
                    re.I,
                )
            )
        )
        basis = "结合本场预报" if need_report and not issue else "分析拍摄问题"
        writer(
            {
                "step": "DeepSeek 规划核查项",
                "method": "planner",
                "detail": f"{candidates} · {basis}",
            }
        )
        try:
            model = ChatDeepSeek(
                model=settings.deepseek_model,
                api_key=settings.deepseek_api_key,
                timeout=18,
                max_retries=0,
                max_tokens=policy.model_tokens,
                extra_body={"thinking": {"type": "disabled"}},
            )
            catalog = json.dumps(
                [{key: c[key] for key in ("id", "title", "answer", "limit")} for c in hits],
                ensure_ascii=False,
                separators=(",", ":"),
            )
            system = instructions.prompt(ended=ended, outside=bool(issue), practical=practical)
            turns = [{"question": t.question[:64], "answer": t.answer[:72]} for t in history[-3:]]
            payload = {}
            if settings_request:
                payload["拍摄场景"] = (
                    "未指定" if issue else "朝霞" if event.period == "morning" else "晚霞"
                )
                system += (
                    "本轮询问拍摄参数，选 technique，card 填 null。沿用前文明确的拍摄对象，"
                    "前文仅讨论气象时按拍摄场景给风光起步参数。用光圈优先、ISO、快门和高光检查说明如何调整。"
                    "不把气象指标当成相机设置，不假设用户设备。"
                )
            if need_report:
                payload["场次"] = "无对应预报" if issue else scene(event)
                if not issue and not ended:
                    payload["拍摄建议"] = event.shooting.label
                payload["本场报告"] = (
                    {}
                    if issue
                    else event.model_dump(
                        mode="json",
                        include={
                            "forecast_model",
                            "level",
                            "models",
                            "aod",
                            "surface",
                            "vividness",
                            "vividness_index",
                            "direction",
                        },
                    )
                )
            if practical and turns:
                payload["更早的提问"] = [t["question"] for t in turns[:-1]]
                payload["上轮提问"] = turns[-1]["question"]
                payload["上轮回答摘要"] = turns[-1]["answer"]
            else:
                payload["最近问答"] = turns
            payload["新问题"] = q
            context = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            result = await model.ainvoke(
                [("system", system + "检索资料" + catalog), ("human", context)],
                response_format={"type": "json_object"},
            )
            tokens = (result.usage_metadata or {}).get("total_tokens", 0)
            plan = parse_plan(result.content, policy)
            writer(
                {
                    "step": "校验模型方案",
                    "method": "schema",
                    "detail": f"通过结构校验 · {len(plan.actions)} 项候选动作",
                }
            )
            mode = "DeepSeek"
        except Exception as exc:
            log.warning("planner_fallback error=%s", type(exc).__name__)
            mode = "模型不可用，已切换规则"
            writer(
                {
                    "step": "已切换到本地规则",
                    "method": "fallback",
                    "detail": "模型未返回可用结果",
                    "warning": True,
                }
            )
    else:
        writer({"step": "按本地规则选择核查项", "method": "rules", "detail": candidates})
    if not issue and plan and plan.actions == ["provenance"]:
        return {
            "todo": ["provenance"],
            "mode": mode + " · 预报来源说明",
            "answers": [],
            "steps": [],
            "tokens": tokens,
            "card": None,
        }
    if regional or (not issue and plan and "nearby" in plan.actions):
        return {
            "todo": ["nearby"],
            "mode": mode + " · 区域预报",
            "answers": [],
            "steps": [],
            "tokens": tokens,
            "card": None,
        }
    evidence = next((c for c in hits if c["id"] in PRACTICE_IDS), None)
    if (
        settings_request
        and not issue
        and policy.allow_general_advice
        and (plan is None or "shooting" not in plan.actions)
    ):
        # 模型未给出可用拍法时，询问真正影响曝光的条件，不回传无关天气卡或范围拒答。
        subject = "朝霞" if event.period == "morning" else "晚霞"
        return {
            "todo": ["shooting"],
            "mode": "拍摄条件确认",
            "answers": [],
            "steps": [],
            "tokens": tokens,
            "card": None,
            "explanation": f"拍{subject}时，你用手机还是相机？想拍风景、人像，还是长曝光？这些会影响光圈和快门的选择。",
        }
    if plan is None and practical and evidence:
        plan = Plan(actions=["shooting"], topic="equipment", card=evidence["id"])
    elif plan is None and practical:
        return decline(
            issue
            or (
                policy.refusal
                if policy.mode == "weather_only"
                else "当前没有匹配的摄影资料，暂时无法生成拍摄建议。"
            ),
            tokens,
        )
    if plan is None:
        plan = rules(q)
        if hits and (
            plan.actions == ["unsupported"] or (query != q and "surface" not in plan.actions)
        ):
            plan = Plan(actions=["knowledge"])
        if hits and "knowledge" in plan.actions:
            plan.card = hits[0]["id"]
    todo = list(dict.fromkeys(plan.actions))
    # 气象工具独立于摄影主题。模型若把知识卡误标成实拍，按已检索的气象证据纠正。
    weather_card = any(c["id"] == plan.card and c["id"] not in PRACTICE_IDS for c in hits)
    if "shooting" in todo and not practical and (weather_card or plan.topic == "knowledge"):
        todo = list(dict.fromkeys("knowledge" if t == "shooting" else t for t in todo))
    if "unsupported" in todo:
        return decline(issue or policy.refusal, tokens)
    if issue and "shooting" not in todo:
        return decline(issue, tokens)
    if "direction" in todo and not policy.direction_lookup:
        todo.remove("direction")
        if not todo:
            return decline("当前未开启太阳方向远处云量补查。", tokens)
    # 实拍问题不能被通用预报或倒影风速模板覆盖。只有实际检索通过的资料才能引用。
    if "shooting" in todo or (practical and evidence) or plan.card in PRACTICE_IDS:
        # 器材资料有固定分类。其余建议以模型的语义分类和当前允许的主题为准。
        topic = "equipment" if plan.card in PRACTICE_IDS or "shooting" not in todo else plan.topic
        if not policy.allows(topic) or (plan.topic and not policy.allows(plan.topic)):
            return decline(policy.refusal, tokens)
        chosen = next((c for c in hits if c["id"] == plan.card and c["id"] in PRACTICE_IDS), None)
        advice = plan.explanation or ""
        if "shooting" not in todo and not chosen:
            advice = ""
        advice = "" if plan.card and not chosen else validated_advice(advice, query)
        if not advice and not chosen and plan.card is None and "shooting" not in todo:
            chosen = evidence
        if not chosen and not policy.allow_general_advice:
            return decline("当前只依据知识卡回答，暂时没有匹配的摄影资料。", tokens)
        if not chosen and not advice:
            if plan.explanation:
                return decline("这次生成的拍摄建议未通过校验，请重试。", tokens)
            return decline("还缺少拍摄条件。能说说想拍出什么效果吗？", tokens)
        if chosen:
            mode = "DeepSeek · 知识库生成" if advice else "摄影知识卡"
        elif advice:
            mode = "DeepSeek · 拍摄建议"
        return {
            "todo": ["shooting"] if issue else ["shooting", *supporting_tools(q, todo)],
            "card": chosen,
            "explanation": advice or None,
            "answers": [],
            "steps": [],
            "mode": mode,
            "tokens": tokens,
        }
    if direct:
        todo = [
            "forecast",
            *[t for t in todo if t not in ("forecast", "unsupported", "knowledge")],
        ][:3]
    elif wind_follow:
        todo = ["wind"]
    if PARTICLES.search(q) and "surface" not in todo:
        todo = ["surface", *todo][:3]
    if event.ended and "direction" in todo:
        # 过期预报允许解释太阳朝向，但不能用最新低云代替此前的观测。
        todo = list(dict.fromkeys("time" if t == "direction" else t for t in todo))
    card = None
    explanation = None
    if "knowledge" in todo:
        # 规划器可以拒绝全部候选，未知编号也不得自动引用首条。
        card = next((c for c in hits if c["id"] == plan.card), None)
        if (
            card
            and plan.card == card["id"]
            and plan.explanation
            and not (event.ended and re.search("出发|出门|赶去|复查|实况显示", plan.explanation))
            and not re.search(
                r"\d|https?://|www\.|[%<>]|一定会|保证|必然会", plan.explanation, re.I
            )
        ):
            explanation = plan.explanation
            mode = "DeepSeek · 知识库生成"
        elif card and mode == "DeepSeek":
            mode = "DeepSeek 规划 · 知识卡原文"
    if "knowledge" in todo and card is None and ("forecast" in todo or "surface" in todo):
        todo.remove("knowledge")
    return {
        "todo": todo,
        "focus": plan.focus,
        "explanation": explanation,
        "card": card,
        "mode": mode,
        "answers": [],
        "steps": [],
        "tokens": tokens,
    }


async def execute(s: State, *, writer: StreamWriter = lambda _: None):
    e = s["event"]
    tool, *pending = s["todo"]
    names = []
    a, b = e.models["GFS"], e.models["ECMWF"]

    def pair(attr, unit):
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


def build_graph():
    graph = StateGraph(State)
    graph.add_node("plan", decide)
    graph.add_node("tool", execute)
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "tool")
    graph.add_conditional_edges("tool", lambda state: "tool" if state["todo"] else END)
    return graph.compile()


graph = build_graph()
