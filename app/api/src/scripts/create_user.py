import asyncio
import sys

from sqlalchemy import select

from src.services.auth import hash_password
from src.models import User  # поправьте путь под ваш проект


async def main(email: str, password: str) -> None:
    from src.db import SessionLocal  # как у вас называется sessionmaker

    async with SessionLocal() as session:
        existing = await session.scalar(
            select(User).where(User.email == email)
        )
        if existing:
            print(f"Пользователь {email} уже существует (id={existing.id})")
            return
        user = User(email=email, password_hash=hash_password(password))
        session.add(user)
        await session.commit()
        print(f"Создан пользователь id={user.id}, email={email}")

if __name__ == "__main__":
    email, password = sys.argv[1], sys.argv[2]
    asyncio.run(main(email, password))
