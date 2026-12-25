"""按问题裁剪模型上下文，校验候选计划并保留调用消耗。"""

import logging
import re

from langchain_deepseek import ChatDeepSeek
from langgraph.types import StreamWriter

from app.agent.contracts import Plan, parse_plan
from app.agent.memory import Turn
from app.agent.messages import build_messages
from app.agent.policy import Instructions
from app.core.config import settings
from app.domain.forecast import Event

log = logging.getLogger(__name__)


# instructions：本轮固定使用的策略和提示词配置。
# event：本次计算或回答所依据的预报场次。
# q：当前问题文本。
# history：通过场次与模式校验的近期问答摘要。
# hits：检索并重排后允许引用的候选知识卡。
# ended：拍摄窗口是否已结束，用于区分回看和出发建议。
# issue：场次无法匹配时的原因，正常时为空。
# practical：是否在询问摄影实操。
# settings_request：是否需要具体的拍摄参数建议。
# writer：将节点执行进度发回事件流的回调。
async def propose_plan(
    instructions: Instructions,
    event: Event,
    q: str,
    history: list[Turn],
    hits: list[dict],
    *,
    ended: bool,
    issue: str | None,
    practical: bool,
    settings_request: bool,
    writer: StreamWriter,
) -> tuple[Plan | None, str, int]:
    """返回空计划时由上层选择本地规则，已通过校验的拒答仍是有效计划。"""
    policy = instructions.policy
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
            result = await model.ainvoke(
                build_messages(
                    instructions,
                    event,
                    q,
                    history,
                    hits,
                    ended=ended,
                    issue=issue,
                    practical=practical,
                    settings_request=settings_request,
                    need_report=need_report,
                ),
                response_format={"type": "json_object"},
            )
            # 先记下本次用量，再校验方案。格式不合格时调用也已经发生。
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
        # 模型请求和解析都可能失败。仅记录异常类型，交回规划器走本地分支。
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
    return plan, mode, tokens
