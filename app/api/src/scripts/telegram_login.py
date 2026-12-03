import asyncio
from telethon import TelegramClient

from src.config import settings
from src.worker.worker import sessions_path


async def main() -> None:
    client = TelegramClient(sessions_path(), settings.telegram_api_id, settings.telegram_api_hash)
    await client.start()
    me = await client.get_me()
    print(f"Успешно авторизованы как: {me.first_name} (@{me.username})")
    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
