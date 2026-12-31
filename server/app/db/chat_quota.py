"""按访客统计已受理的提问，和模型按次预扣的费用分开。"""

import hashlib
from datetime import date

from sqlalchemy import Date, bindparam, delete, text

from app.db.models import ChatVisitorUsage
from app.db.session import sessions


async def claim_question(owner: str, day: date, limit: int) -> bool:
    # 每天更换摘要，不存 Cookie 原文、IP 或可直接关联聊天记忆的键。
    visitor = hashlib.sha256(f"{day}/{owner}".encode()).hexdigest()
    async with sessions.begin() as db:
        count = await db.scalar(
            text("""
            INSERT INTO chat_visitor_usage (day, visitor, questions) VALUES (:day, :visitor, 1)
            ON CONFLICT (day, visitor) DO UPDATE SET questions = chat_visitor_usage.questions + 1
            WHERE chat_visitor_usage.questions < :quota RETURNING questions
        """).bindparams(bindparam("day", type_=Date())),
            dict(day=day, visitor=visitor, quota=limit),
        )
        return count is not None


async def purge_questions(today: date) -> None:
    async with sessions.begin() as db:
        await db.execute(delete(ChatVisitorUsage).where(ChatVisitorUsage.day < today))
