"""仅清理旧版已过期的访客计数。新版不再生成记录。"""

from datetime import date

from sqlalchemy import delete

from app.db.models import ChatVisitorUsage
from app.db.session import sessions


async def purge_questions(today: date) -> None:
    async with sessions.begin() as db:
        await db.execute(delete(ChatVisitorUsage).where(ChatVisitorUsage.day < today))
