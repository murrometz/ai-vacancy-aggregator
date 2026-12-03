import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.services.auth import get_current_user
from src.db import get_db
from src.models import Resume, SearchQuery, User
from src.services.channel_ranker import MAX_CHANNELS_PER_RUN, SKIP_THRESHOLD, rank_channels
from src.services.llm_service import build_profile_text, llm_client

router = APIRouter(prefix="/api/searches", tags=["searches"])

MAX_MANUAL_CHANNELS = 10


class SearchIn(BaseModel):
    query_text: str
    telegram_channels: str = ""
    work_format: str | None = None
    salary_min: int | None = None
    salary_max: int | None = None
    resume_id: uuid.UUID | None = None

    @field_validator("telegram_channels")
    @classmethod
    def limit_channels(cls, v: str) -> str:
        channels = [c.strip() for c in v.split(",") if c.strip()]
        if len(channels) > MAX_MANUAL_CHANNELS:
            raise ValueError(
                "Не больше 10 каналов на поиск — каждый канал это запросы к Telegram "
                "и расходы на скоринг"
            )
        return ", ".join(channels)  # заодно триммим пробелы и убираем пустые


class SearchOut(SearchIn):
    id: uuid.UUID
    is_active: bool
    ranked_channels: str | None = None
    channels_ranked_at: datetime | None = None

    class Config:
        from_attributes = True


@router.get("", response_model=list[SearchOut])
async def list_searches(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(SearchQuery).where(SearchQuery.user_id == user.id).order_by(SearchQuery.created_at))
    return result.scalars().all()


@router.post("", response_model=SearchOut)
async def create_search(body: SearchIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if body.resume_id is not None:
        resume = await db.scalar(select(Resume).where(Resume.id == body.resume_id, Resume.user_id == user.id))
        if not resume:
            raise HTTPException(status_code=404, detail="Resume not found")
    sq = SearchQuery(user_id=user.id, **body.model_dump())
    db.add(sq)
    await db.commit()
    await db.refresh(sq)
    return sq


@router.delete("/{search_id}")
async def delete_search(search_id: uuid.UUID, user: User = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)):
    sq = await db.scalar(select(SearchQuery).where(SearchQuery.id == search_id, SearchQuery.user_id == user.id))
    if not sq:
        raise HTTPException(status_code=404, detail="Search not found")
    await db.delete(sq)
    await db.commit()
    return {"ok": True}


@router.post("/{search_id}/refresh-channels", response_model=SearchOut)
async def refresh_channels(
        search_id: uuid.UUID,
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
) -> SearchQuery:
    sq = await db.scalar(
        select(SearchQuery).where(SearchQuery.id == search_id, SearchQuery.user_id == user.id)
    )
    if not sq:
        raise HTTPException(status_code=404, detail="Search not found")

    resume = (
        await db.scalar(select(Resume).where(Resume.id == sq.resume_id, Resume.user_id == user.id))
        if sq.resume_id else None
    )
    resume_text = resume.content if resume else "резюме не задано"

    profile = build_profile_text(sq, resume_text)
    ranked_pairs = await rank_channels(llm_client, profile)
    ranked = [
        c.username if c.username.startswith("@") else f"@{c.username}"
        for c, priority in ranked_pairs
        if priority <= SKIP_THRESHOLD
    ][:MAX_CHANNELS_PER_RUN]

    sq.ranked_channels = ", ".join(ranked)
    sq.channels_ranked_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(sq)
    return sq
