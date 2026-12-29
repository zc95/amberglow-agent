"""8.1 对照同一份预报的两种工具循环。只读本地快照，传 --live 才会调用付费模型。"""

import argparse
import asyncio
import json
from collections import Counter
from datetime import datetime, timedelta
from time import perf_counter

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, ToolCallLimitMiddleware
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from langchain_deepseek import ChatDeepSeek
from openai import AsyncOpenAI

from app.agent.context import MAX_OUTPUT_TOKENS
from app.agent.runner import MAX_TOOL_CALLS, MAX_TOOL_ROUNDS, validate_tool_calls
from app.agent.tools.forecast import ForecastArgs, get_forecast
from app.agent.tools.registry import TOOL_SCHEMAS
from app.api.routes.chat import REPLY_TIMEOUT_SECONDS
from app.core.config import settings
from app.db import snapshots
from app.db.session import engine
from app.domain.astronomy import TZ
from app.domain.places import LABELS

# 预期调用只给评测程序使用，不传给模型。比较题允许一次提出两次查询，顺序不限。
CASES = {
    "concept": ("什么是摄影中的剪影？", []),
    "lookup": ("明早的低云量是多少？", ["GFS"]),
    "compare": ("对比明早 GFS 和 ECMWF 的低云量，相差多少个百分点？", ["GFS", "ECMWF"]),
}
SCHEMA = next(t for t in TOOL_SCHEMAS if t["function"]["name"] == "get_forecast")
OPTIONS = dict(
    model=settings.deepseek_model,
    temperature=0.2,
    max_tokens=MAX_OUTPUT_TOKENS,
    extra_body={"thinking": {"type": "disabled"}},
)


# 共享工具声明，避免框架省略 JSON Schema 标题导致两边输入不同。
def forecast_tool(lookup):
    return StructuredTool.from_function(
        lookup,
        name="get_forecast",
        description=SCHEMA["function"]["description"],
        args_schema=SCHEMA["function"]["parameters"],
    )


# 方式一：手动把工具调用和结果追加到 messages，再发给模型。省略网页的推流和记忆。
async def native(client, prompt, question, lookup):
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": question}]
    tool = convert_to_openai_tool(forecast_tool(lookup))
    usage, ids = [], set()
    for turn in range(MAX_TOOL_ROUNDS + 1):
        response = await client.chat.completions.create(
            **OPTIONS, messages=messages, tools=[tool], tool_choice="auto"
        )
        usage.append(response.usage.total_tokens if response.usage else None)
        choice = response.choices[0]
        if choice.finish_reason == "stop" and choice.message.content:
            return choice.message.content, usage
        if turn == MAX_TOOL_ROUNDS or choice.finish_reason != "tool_calls":
            raise ValueError("未正常结束")
        calls = validate_tool_calls(choice.message.tool_calls or [], {"get_forecast"}, ids)
        messages.append({"role": "assistant", "tool_calls": calls})
        for call in calls:
            ids.add(call["id"])
            result = lookup(**json.loads(call["function"]["arguments"]))
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})


# 方式二：把相同的工具和提示词交给 create_agent，由框架管理循环和消息回填。
async def langchain(model, prompt, question, lookup):
    agent = create_agent(
        model,
        tools=[forecast_tool(lookup)],
        system_prompt=prompt,
        middleware=[
            ModelCallLimitMiddleware(run_limit=MAX_TOOL_ROUNDS + 1, exit_behavior="error"),
            ToolCallLimitMiddleware(run_limit=MAX_TOOL_CALLS, exit_behavior="error"),
        ],
    )
    state = await agent.ainvoke({"messages": [{"role": "user", "content": question}]})
    replies = [m for m in state["messages"] if isinstance(m, AIMessage)]
    last = replies[-1]
    if last.response_metadata.get("finish_reason") != "stop" or not last.text.strip():
        raise ValueError("未正常结束")
    return last.text, [(m.usage_metadata or {}).get("total_tokens") for m in replies]


async def compare(snap, cases):
    tomorrow = datetime.now(TZ).date() + timedelta(days=1)
    prompt = (
        f"你是拍摄助手。当前城市{LABELS[snap.city]}，明天是{tomorrow}，页面选中 GFS。"
        "概念题直接回答。查预报只用工具返回的数据，每次查询一种模式的一个场次。"
        "0 是有效值，缺测不要猜。用中文简短回答。"
    )
    client_options = dict(
        api_key=settings.deepseek_api_key.get_secret_value(),
        base_url=str(settings.deepseek_base_url),
        max_retries=0,
        timeout=30,
    )
    model = ChatDeepSeek(**client_options, **OPTIONS)
    async with AsyncOpenAI(**client_options) as client:
        for key in cases:
            question, modes = CASES[key]
            expected = Counter((tomorrow, "morning", mode) for mode in modes)
            print(f"\n{question}")
            for run, backend in [(native, client), (langchain, model)]:
                await measure(run, backend, snap, prompt, question, expected)


async def measure(run, backend, snap, prompt, question, expected):
    calls = []

    # 快照由程序提供，模型只能指定日期、场次和模式。两条路径复用同一份校验和计算。
    def lookup(**kwargs):
        args = ForecastArgs.model_validate_json(json.dumps(kwargs))
        result = get_forecast(snap, args)
        calls.append((args.day, args.period, args.forecast_model))
        return json.dumps(result, ensure_ascii=False)

    start = perf_counter()
    async with asyncio.timeout(REPLY_TIMEOUT_SECONDS):
        answer, usage = await run(backend, prompt, question, lookup)
    elapsed = round((perf_counter() - start) * 1000)
    actual = Counter(calls)
    tokens = sum(usage) if None not in usage else "未知"
    print(
        f"{run.__name__} | 模型 {len(usage)} 次 | 工具 {len(calls)} 次 | "
        f"误调 {(actual - expected).total()} 漏调 {(expected - actual).total()} | "
        f"{elapsed} ms | {tokens} tokens"
    )
    print(answer)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--city", required=True, help="今天已打开过预报的城市 ID")
    parser.add_argument("--case", choices=CASES, help="只测一题，默认比较全部三题")
    parser.add_argument("--live", required=True, action="store_true", help="确认调用模型")
    args = parser.parse_args()
    if not settings.deepseek_api_key.get_secret_value():
        parser.error("请先配置 DEEPSEEK_API_KEY")
    try:
        snap = await snapshots.latest(args.city)
        if not snap:
            parser.error("本地没有当天快照，请先在网页打开该城市的预报")
        print(f"{LABELS[snap.city]} · 快照 {snap.fetched_at.isoformat(timespec='seconds')}")
        await compare(snap, [args.case] if args.case else CASES)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
