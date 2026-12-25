"""模型选择只读动作，执行器拥有地点、时间、预报数值和引用的最终决定权。"""

import re

from langgraph.types import StreamWriter

from app.agent.contracts import PARTICLES, Plan, State
from app.agent.guardrails import supporting_tools, validated_advice
from app.agent.memory import select_scene
from app.agent.model_planner import propose_plan
from app.agent.planning_rules import is_time_request, rules
from app.agent.policy import store
from app.agent.tools.forecast import (
    quality_question,
    report_question,
)
from app.agent.tools.nearby import regional_request
from app.agent.tools.provenance import source_request
from app.domain.photography import (
    FOLLOW,
    PRACTICE_IDS,
    parameter_query,
    shooting_question,
)
from app.rag.knowledge import retrieve


# s：LangGraph 当前状态，包含问题、场次和工具执行信息。
# writer：将节点执行进度发回事件流的回调。
async def decide(s: State, *, writer: StreamWriter = lambda _: None):
    # 固定本轮的策略和提示词，避免一次问答中途读到两套配置。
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

    # message：返回给用户的提示文本。
    # tokens：本轮已经产生的模型用量，回退时仍需统计。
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
    # 数据来源可以直接从系统接入方式解释，不需要检索或请求生成模型。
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
    if not issue and is_time_request(q, has_history=bool(history)):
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
    # 检索只提供候选证据，后续还要按主题权限和模型返回的卡片编号筛选。
    hits = await retrieve(query, writer)
    if not policy.allows("equipment"):
        hits = [c for c in hits if c["id"] not in PRACTICE_IDS]
    plan, mode, tokens = await propose_plan(
        instructions,
        event,
        q,
        history,
        hits,
        ended=ended,
        issue=issue,
        practical=practical,
        settings_request=settings_request,
        writer=writer,
    )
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
    # 只有缺少可用计划时才启用规则。模型明确选择的拒答也属于有效计划。
    if plan is None:
        plan = rules(q)
        if hits and (
            plan.actions == ["unsupported"] or (query != q and "surface" not in plan.actions)
        ):
            plan = Plan(actions=["knowledge"])
        if hits and "knowledge" in plan.actions:
            plan.card = hits[0]["id"]
    # 按首次出现顺序去重，避免同一工具执行两次并重复输出结论。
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
