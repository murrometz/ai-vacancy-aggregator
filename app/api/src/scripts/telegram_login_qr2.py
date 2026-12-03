import asyncio
import os

import qrcode
from telethon import TelegramClient
from telethon.sessions import StringSession


def show_qr(url: str):
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.print_ascii(invert=True)
    print(url)


async def main():
    client = TelegramClient(
        StringSession(),
        int(os.environ["TELEGRAM_API_ID"]),
        os.environ["TELEGRAM_API_HASH"],
    )
    await client.connect()

    while not await client.is_user_authorized():
        qr_login = await client.qr_login()
        print("\nОтсканируйте QR в Telegram: Настройки -> Устройства -> Подключить устройство\n")
        show_qr(qr_login.url)
        try:
            await asyncio.wait_for(qr_login.wait(), timeout=30)
        except asyncio.TimeoutError:
            print("\nТокен устарел, обновляю QR...\n")
            continue

    print("\nУспех! STRING_SESSION:")
    print(client.session.save())
    await client.disconnect()


asyncio.run(main())