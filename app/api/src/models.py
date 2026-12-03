import uuid
from datetime import date, datetime
from sqlalchemy import (
    Boolean, Date, DateTime, SmallInteger, BigInteger, Text,
    ForeignKey, Index, UniqueConstraint, func, text
)
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

ID = UUID(as_uuid=True)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(ID, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid())
    email: Mapped[str] = mapped_column(Text, unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    display_name: Mapped[str | None]
    theme: Mapped[str] = mapped_column(Text, default="light")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Resume(Base):
    __tablename__ = "resumes"

    id: Mapped[uuid.UUID] = mapped_column(ID, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid())
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str]
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CoverLetterTemplate(Base):
    __tablename__ = "cover_letter_templates"

    id: Mapped[uuid.UUID] = mapped_column(ID, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid())
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str]
    template_text: Mapped[str] = mapped_column(Text)
    auto_adapt: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SearchQuery(Base):
    __tablename__ = "search_queries"

    id: Mapped[uuid.UUID] = mapped_column(ID, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid())
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    query_text: Mapped[str] = mapped_column(Text)
    telegram_channels: Mapped[str] = mapped_column(Text, default="")  # "@chan1,@chan2"
    work_format: Mapped[str | None]
    salary_min: Mapped[int | None]
    salary_max: Mapped[int | None]
    # FK ведут на UUID-колонки (миграция 0005): тип должен быть uuid.UUID,
    # иначе autogenerate предлагает смену типа, а арифметика/сравнения с int сломаются
    resume_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("resumes.id", ondelete="SET NULL"))
    cover_letter_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cover_letter_templates.id", ondelete="SET NULL"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ranked_channels: Mapped[str | None] = mapped_column(Text)          # каналы через запятую
    channels_ranked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Vacancy(Base):
    """Вакансия глобальная: хранится один раз, без привязки к пользователю или запросу.
    Скор, категория и статус отклика живут в Match — соответствии пары «запрос × вакансия»."""
    __tablename__ = "vacancies"
    __table_args__ = (
        # дедуп по контенту: тот же текст у любого источника
        UniqueConstraint("source", "vacancy_url", "content_hash", name="uq_vacancy_dedup"),
        # дедуп по источнику: то же сообщение канала / та же вакансия HH.
        # Частичный индекс, потому что source_id nullable:
        # в PostgreSQL уникальность не распространяется на NULL,
        # а условие отсекает NULL-строки от взаимных конфликтов.
        Index(
            "uq_vacancy_source_id",
            "source", "source_id",
            unique=True,
            postgresql_where=text("source_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(ID, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid())

    title: Mapped[str]
    company_name: Mapped[str | None]
    company_url: Mapped[str | None]
    vacancy_url: Mapped[str]
    source: Mapped[str]  # 'hh' | 'telegram' | ...
    source_id: Mapped[str | None]
    raw_text: Mapped[str | None] = mapped_column(Text)
    content_hash: Mapped[str]

    # паспорт вакансии: вытащен LLM из текста, свойство самой вакансии
    work_format: Mapped[str | None]
    salary_min: Mapped[int | None]
    salary_max: Mapped[int | None]
    salary_currency: Mapped[str | None]
    location: Mapped[str | None]
    telegram: Mapped[str | None]
    email: Mapped[str | None]
    other_contacts: Mapped[str | None] = mapped_column(Text)
    # контакт того, кто отправил сообщение: username автора поста,
    # а не то, что удалось вытащить regex-ом из текста вакансии
    sender_contact: Mapped[str | None]

    date_posted: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    date_created: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    matches = relationship("Match", back_populates="vacancy", cascade="all, delete-orphan")


class Match(Base):
    """Соответствие «запрос × вакансия». Скор зависит от пары: один и тот же текст
    для разных запросов (и разных пользователей) получает свою оценку.
    Пользователь достижим через search_query → user_id."""
    __tablename__ = "matches"
    __table_args__ = (
        # одна вакансия один раз на запрос
        Index(
            "uq_match_query_vacancy",
            "search_query_id", "vacancy_id",
            unique=True,
            postgresql_where=text("search_query_id IS NOT NULL"),
        ),
        # вкладки: match / conflict / weak / other / pending
        Index("ix_match_query_category", "search_query_id", "match_category"),
    )

    id: Mapped[uuid.UUID] = mapped_column(ID, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid())
    vacancy_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("vacancies.id", ondelete="CASCADE"), index=True)
    search_query_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("search_queries.id", ondelete="CASCADE")
    )

    skills_match: Mapped[int | None] = mapped_column(SmallInteger)
    experience_match: Mapped[int | None] = mapped_column(SmallInteger)
    average_match: Mapped[int | None] = mapped_column(SmallInteger)
    query_conflict: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    conflict_reasons: Mapped[list | None] = mapped_column(JSONB)
    match_category: Mapped[str] = mapped_column(Text, default="pending", server_default="pending")
    match_summary: Mapped[str | None] = mapped_column(Text)
    low_confidence: Mapped[bool] = mapped_column(Boolean, default=False)

    # действия пользователя над этой парой
    status: Mapped[str] = mapped_column(Text, default="new")
    application_sent: Mapped[bool] = mapped_column(Boolean, default=False)

    date_created: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    vacancy = relationship("Vacancy", back_populates="matches")
    search_query = relationship("SearchQuery")

    @property
    def search_query_text(self) -> str | None:
        return self.search_query.query_text if self.search_query else None


class ScoringQuotaUsage(Base):
    """Суточный счётчик скорингов по пользователю.

    Лимит SCORE_DAILY_LIMIT теперь считается per-user, а не на весь воркер:
    одна строка на пару (user_id, day). Счётчик персистентный — рестарт
    воркера и работа нескольких воркеров не сбрасывают и не дублируют счёт.

    Логика вставки — в src/services/scoring_quota.py (pg_insert + on_conflict_do_update).
    """
    __tablename__ = "scoring_quota_usage"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ID,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # день в UTC — ключ вместе с user_id; инкремент атомарно через ON CONFLICT
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    scored: Mapped[int] = mapped_column(server_default="0")


class EventLog(Base):
    """Бизнес-события наблюдаемости: квота, усечённый режим, фолбэки батчей.
    Только та семантика, которую не видно в Prometheus/Loki (см. ТЗ)."""
    __tablename__ = "event_log"
    __table_args__ = (
        # индексы повторяют миграцию 0010 — модель не расходится с БД,
        # если когда-нибудь включите autogenerate
        Index("idx_event_log_type_created", "event_type", "created_at"),
        Index("idx_event_log_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    trace_id: Mapped[str | None] = mapped_column(Text)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    event_type: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text, default="info")
    payload: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'"))
