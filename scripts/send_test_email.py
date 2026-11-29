"""
Проверить настройки почты из .env — отправить тестовое письмо.

    python scripts/send_test_email.py you@example.com
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config import settings  # noqa: E402
from app.core.emails import send_email  # noqa: E402


async def main(to_email: str) -> None:
    print(f"Provider: {settings.EMAIL_PROVIDER}, host: {settings.SMTP_HOST}, from: {settings.EMAIL_FROM}")
    await send_email(
        to_email=to_email,
        subject="Allergy Tracker: тестовое письмо",
        html="<p>Почта настроена ✅</p>",
        text="Почта настроена ✅",
    )
    print("Sent.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python scripts/send_test_email.py you@example.com")
    asyncio.run(main(sys.argv[1]))
