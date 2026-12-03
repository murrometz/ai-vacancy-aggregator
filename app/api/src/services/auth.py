import bcrypt
import jwt
import re
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.db import get_db
from src.models import User

bearer = HTTPBearer(auto_error=False)

if not settings.jwt_secret:
    raise RuntimeError("JWT_SECRET is not set")

# Внутренний лимит алгоритма bcrypt: вход длиннее 72 байт в версии 5+
# вызывает ValueError, в более старых молча обрезался. Обрезаем явно,
# чтобы старые хеши оставались проверяемыми, а verify не падал на 500.
MAX_PASSWORD_BYTES = 72


def _to_bytes(password: str) -> bytes:
    return password.encode("utf-8")[:MAX_PASSWORD_BYTES]


def password_too_long(password: str) -> bool:
    """Пароль длиннее внутреннего лимита bcrypt. На регистрации такую длину
    отклоняем с 422 (см. роутер), а не молча обрезаем — пользователь должен
    знать, что его пароль сохранился целиком. Сама обрезка в _to_bytes
    остаётся как страховка для verify и для паролей, созданных до этой правки."""
    return len(password.encode("utf-8")) > MAX_PASSWORD_BYTES


def hash_password(password: str) -> str:
    return bcrypt.hashpw(_to_bytes(password), bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(_to_bytes(password), password_hash.encode())
    except ValueError:
        # сломанный или некорректный хеш в БД — считаем это неверным паролем
        return False


def create_access_token(user_id: uuid.UUID) -> str:
    payload = {
        "sub": str(user_id),
        "exp": datetime.now(timezone.utc) + timedelta(days=14),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


async def get_current_user(
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
        db: AsyncSession = Depends(get_db),
) -> User:
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    try:
        payload = jwt.decode(credentials.credentials, settings.jwt_secret, algorithms=["HS256"])
        user_uuid = uuid.UUID(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    user = await db.scalar(select(User).where(User.id == user_uuid))

    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return user


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_email(email: str) -> str:
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=422, detail="Invalid email")
    return email.lower()
