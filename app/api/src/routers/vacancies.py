import logging
import uuid
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.services.auth import get_current_user
from src.db import get_db, get_db_session
from src.models import Match, SearchQuery, User, Vacancy
# from src.services.collect import collect_for_query
from src.observability.logging import get_logger

log = get_logger(__name__)
router = APIRouter(prefix="/api/vacancies", tags=["vacancies"])


class VacancyOut(BaseModel):
    # id пары «запрос × вакансия»: статус отклика и application_sent живут в Match,
    # поэтому фронту нужен именно match_id для действий (отклик, «ошибка» и т.д.)
    match_id: uuid.UUID
    # поля вакансии — общие для всех, кто её видит
    title: str
    company_name: str | None
    company_url: str | None
    vacancy_url: str
    source: str
    raw_text: str | None
    work_format: str | None
    salary_min: int | None
    salary_max: int | None
    salary_currency: str | None
    telegram: str | None
    email: str | None
    other_contacts: str | None
    sender_contact: str | None
    date_posted: datetime | None = None
    date_created: datetime | None = None
    vacancy_id: uuid.UUID
    # скор и статус — свойства пары «запрос × вакансия»
    skills_match: int | None
    experience_match: int | None
    average_match: int | None
    query_conflict: bool = False
    conflict_reasons: list[str] | None = None
    match_category: str = "pending"
    match_summary: str | None
    low_confidence: bool
    status: str
    application_sent: bool
    search_query_id: uuid.UUID | None
    search_query_text: str | None = None

    class Config:
        from_attributes = True

def _to_out(m: Match, v: Vacancy) -> VacancyOut:
    return VacancyOut(
        # идентификаторы
        match_id=m.id,
        vacancy_id=v.id,
        search_query_id=m.search_query_id,
        # паспорт вакансии
        title=v.title,
        company_name=v.company_name,
        company_url=v.company_url,
        vacancy_url=v.vacancy_url,
        source=v.source,
        raw_text=v.raw_text,
        work_format=v.work_format,
        salary_min=v.salary_min,
        salary_max=v.salary_max,
        salary_currency=v.salary_currency,
        telegram=v.telegram,
        email=v.email,
        other_contacts=v.other_contacts,
        sender_contact=v.sender_contact,
        date_posted=v.date_posted,
        date_created=v.date_created,
        # скор и статус пары «запрос × вакансия»
        skills_match=m.skills_match,
        experience_match=m.experience_match,
        average_match=m.average_match,
        query_conflict=m.query_conflict,
        conflict_reasons=m.conflict_reasons,
        match_category=m.match_category,
        match_summary=m.match_summary,
        low_confidence=m.low_confidence,
        status=m.status,
        application_sent=m.application_sent,
        search_query_text=m.search_query.query_text if m.search_query else None,
    )

@router.get("", response_model=list[VacancyOut])
async def list_vacancies(
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
        min_score: int = 0,
        category: str | None = None,
        limit: int = 500,
):
    rows = (await db.execute(
        select_from_user(min_score, user.id, limit, category)
    )).all()
    return [_to_out(m, v) for m, v in rows]


def select_from_user(min_score: int, user_id: uuid.UUID, limit: int, category: str | None = None):
    """min_score=0 — «показать всё», слайдер >0 — «показать только оценённое и релевантное».
    category — вкладка фронта: match | conflict | weak | other | pending; None — все сразу.
    Доступ пользователя: через match.search_query.user_id — вакансии глобальные,
    пользователь не хранится ни в vacancy, ни напрямую в match.
    Сортировка идёт по Match.average_match (итоговая оценка пары)."""
    conditions = []
    score_cond = Match.average_match >= min_score
    if min_score == 0:
        score_cond = Match.average_match.is_(None) | score_cond
    conditions.append(score_cond)
    if category:
        # условия накапливаются, а не перезаписываются:
        # category и min_score теперь работают одновременно
        conditions.append(Match.match_category == category)

    return (
        select(Match, Vacancy)
        .join(Match.vacancy)
        .join(Match.search_query)
        .options(selectinload(Match.search_query))
        .where(SearchQuery.user_id == user_id, *conditions)
        .order_by(
            Match.average_match.desc().nulls_last(),
            Match.date_created.desc(),
            Match.id.asc()
        )
        .limit(limit)
    )


class CollectAccepted(BaseModel):
    started: bool = True

#
# @router.post("/collect/{search_id}", status_code=202, response_model=CollectAccepted)
# async def collect_now(
#         search_id: uuid.UUID,
#         background_tasks: BackgroundTasks,
#         user: User = Depends(get_current_user),
#         db: AsyncSession = Depends(get_db),
# ):
#     sq = await db.scalar(
#         select(SearchQuery).where(
#             SearchQuery.id == search_id, SearchQuery.user_id == user.id
#         )
#     )
#     if not sq:
#         raise HTTPException(status_code=404, detail="Search not found")
#
#     # sq не передаём в задачу: сессия этого запроса закроется вместе с ответом.
#     # Передаём только идентификаторы — задача откроет свою сессию.
#     background_tasks.add_task(run_collect, sq.id, user.id)
#     return CollectAccepted(started=True)


# async def run_collect(search_id: uuid.UUID, user_id: uuid.UUID) -> None:
#     db = await get_db_session()
#     try:
#         sq = await db.scalar(
#             select(SearchQuery).where(
#                 SearchQuery.id == search_id, SearchQuery.user_id == user_id
#             )
#         )
#         if sq is None:
#             return
#         saved = await collect_for_query(db, sq)
#         await db.commit()
#         log.info("collect %s: saved %s", search_id, saved)
#     except Exception:
#         log.exception("collect %s failed", search_id)
#     finally:
#         await db.close()
