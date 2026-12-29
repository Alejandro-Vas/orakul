from sqlalchemy import Index, Integer, REAL, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Event(Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[float] = mapped_column(REAL, nullable=False)
    direction: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[int | None] = mapped_column(Integer)
    username: Mapped[str | None] = mapped_column(Text)
    full_name: Mapped[str | None] = mapped_column(Text)
    chat_id: Mapped[int] = mapped_column(Integer, nullable=False)
    chat_type: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[float | None] = mapped_column(REAL)
    status: Mapped[str | None] = mapped_column(Text)
    msg_id: Mapped[int | None] = mapped_column(Integer)
    total_ms: Mapped[float | None] = mapped_column(REAL)

    __table_args__ = (
        Index("idx_events_user", "user_id"),
        Index("idx_events_ts", "ts"),
        Index("idx_events_msg", "msg_id"),
    )


class UserFact(Base):
    __tablename__ = "user_facts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    fact: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[float] = mapped_column(REAL, nullable=False)

    __table_args__ = (Index("idx_user_facts_user", "user_id"),)


class Meta(Base):
    __tablename__ = "meta"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)