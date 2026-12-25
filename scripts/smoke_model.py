"""显式执行时发送一次短问题，自动化测试不调用付费接口。"""

import asyncio
from datetime import datetime

import httpx

from app.domain.forecast import TZ
from app.services.agent import graph
from app.services.forecasts import forecast


async def main():
    async with httpx.AsyncClient(timeout=10) as client:
        data = await forecast("苏州", client)
        event = next(e for e in data["snapshot"].events if e.end > datetime.now(TZ))
        state = await graph.ainvoke(
            {"question": "值得去吗？太阳方向有没有低云遮挡？", "event": event, "client": client}
        )
        print(data["status"], state["mode"], state["steps"], state["tokens"], state["answers"])
        assert state["mode"] == "DeepSeek" and "补查太阳方向云层" in state["steps"]


if __name__ == "__main__":
    asyncio.run(main())
