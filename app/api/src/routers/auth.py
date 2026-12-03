import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.services.auth import (
    MAX_PASSWORD_BYTES,
    create_access_token,
    hash_password,
    password_too_long,
    validate_email,
    verify_password,
)
from src.services.rate_limit import clear, is_blocked, register_failure
from src.db import get_db
from src.models import User

router = APIRouter(prefix="/api/auth", tags=["auth"])


class AuthIn(BaseModel):
    email: EmailStr
    password: str


class TokenOut(BaseModel):
    token: str
    user_id: uuid.UUID
    display_name: str | None


def _client_ip(request: Request) -> str:
    """IP клиента. За обратным прокси (nginx) реальный адрес приходит в
    X-Forwarded-For; без этого под лимит попадал бы сам прокси и блокировал
    всех сразу. Берём первый адрес цепочки — тот, что прислал клиент."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.post("/register", response_model=TokenOut)
async def register(body: AuthIn, db: AsyncSession = Depends(get_db)):
    email = validate_email(body.email)
    if len(body.password) < 8:
        raise HTTPException(status_code=422, detail="Password must be at least 8 characters")
    if password_too_long(body.password):
        # bcrypt физически не хеширует длиннее 72 байт — молча обрезать нельзя,
        # пользователь должен знать об ограничении до создания аккаунта
        raise HTTPException(status_code=422, detail=f"Password must be at most {MAX_PASSWORD_BYTES} bytes")
    exists = await db.scalar(select(User).where(User.email == email))
    if exists:
        raise HTTPException(status_code=409, detail="Email already registered")
    user = User(email=email, password_hash=hash_password(body.password))
    db.add(user)
    await db.commit()
    return TokenOut(token=create_access_token(user.id), user_id=user.id, display_name=None)


@router.post("/login", response_model=TokenOut)
async def login(body: AuthIn, request: Request, db: AsyncSession = Depends(get_db)):
    email = body.email.lower()
    key = f"{_client_ip(request)}|{email}"
    if is_blocked(key):
        # 429 без деталей: не раскрываем, сколько попыток осталось
        raise HTTPException(status_code=429, detail="Too many failed attempts. Try again later")
    user = await db.scalar(select(User).where(User.email == email))
    if not user or not verify_password(body.password, user.password_hash):
        register_failure(key)
        raise HTTPException(status_code=401, detail="Invalid credentials")
    clear(key)  # успешный вход сбрасывает счётчик провалов
    return TokenOut(token=create_access_token(user.id), user_id=user.id, display_name=user.display_name)
