import asyncio
import os
from telethon import TelegramClient
from telethon.sessions import StringSession
from urllib.parse import quote


async def main():
    client = TelegramClient(
        StringSession(),
        int(os.environ["TELEGRAM_API_ID"]),
        os.environ["TELEGRAM_API_HASH"],
    )
    await client.connect()

    if not await client.is_user_authorized():
        qr = await client.qr_login()
        token = quote(qr.url.split("token=")[1], safe="")
        print("\nОткройте эту ссылку на телефоне (в Telegram):")
        print(f"https://t.me/login?token={token}\n")
        print("Жду подтверждения...")

        while not await client.is_user_authorized():
            try:
                await asyncio.wait_for(qr.wait(), timeout=30)
            except asyncio.TimeoutError:
                # токен QR живёт ~30 секунд, пересоздаём и печатаем свежую ссылку
                qr = await client.qr_login()
                token = quote(qr.url.split("token=")[1], safe="")
                print(f"Ссылка обновлена: https://t.me/login?token={token}\n")

        if await client.is_user_authorized() and os.environ.get("TELEGRAM_PASSWORD"):
            # только если включена 2FA
            try:
                await client.sign_in(password=os.environ["TELEGRAM_PASSWORD"])
            except Exception:
                pass

    print("\nSTRING_SESSION:")
    print(client.session.save())
    await client.disconnect()


asyncio.run(main())
