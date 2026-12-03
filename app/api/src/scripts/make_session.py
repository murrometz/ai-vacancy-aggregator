import asyncio
import os
from dotenv import load_dotenv
from pathlib import Path
from telethon import TelegramClient
from telethon.sessions import StringSession

load_dotenv(Path(__file__).resolve().parent.parent.parent.parent.parent / ".env")

async def main():
    api_id = os.environ["TELEGRAM_API_ID"]
    api_hash = os.environ["TELEGRAM_API_HASH"]
    client = TelegramClient(
        StringSession(),
        int(api_id),
        api_hash,
    )
    await client.start()
    print("\nSTRING_SESSION:")
    print(client.session.save())
    await client.disconnect()

asyncio.run(main())