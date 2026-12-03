from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Literal

from src.services.auth import get_current_user
from src.db import get_db
from src.models import User

router = APIRouter(prefix="/api/user", tags=["user"])


class ThemeIn(BaseModel):
    theme: Literal["light", "dark"]


class ThemeOut(ThemeIn):
    pass


@router.get("/theme", response_model=ThemeOut)
async def get_theme(user: User = Depends(get_current_user)):
    return ThemeOut(theme=user.theme)


@router.put("/theme", response_model=ThemeOut)
async def set_theme(
        body: ThemeIn,
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
):
    user.theme = body.theme
    await db.commit()
    return ThemeOut(theme=user.theme)
