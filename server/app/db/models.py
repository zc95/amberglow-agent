"""城市和获取时间用于查找最新快照，完整预报按 JSON 保存，供地图与问答按 ID 回查。"""

from datetime import date, datetime

from sqlalchemy import JSON, BigInteger, DateTime, Index, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class ForecastSnapshot(Base):
    __tablename__ = "forecast_snapshots"
    # 按城市过滤后再按获取时间排序，正好对应读取最新快照时的查询顺序。
    __table_args__ = (Index("ix_snap_city_time", "city", "fetched_at"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    city: Mapped[str] = mapped_column(String(16))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict] = mapped_column(JSON)


class ChatSpend(Base):
    __tablename__ = "chat_spend"
    day: Mapped[date] = mapped_column(primary_key=True)
    nano: Mapped[int] = mapped_column(BigInteger)


class ChatVisitorUsage(Base):
    __tablename__ = "chat_visitor_usage"
    day: Mapped[date] = mapped_column(primary_key=True)
    visitor: Mapped[str] = mapped_column(String(64), primary_key=True)
    questions: Mapped[int]
