"""
Создать администратора или сделать администратором существующего пользователя.

    python scripts/create_admin.py admin@example.com

Пароль спрашивается в терминале (или берётся из ADMIN_PASSWORD).
Для существующего пользователя пароль можно не вводить — он не изменится.
"""
import argparse
import asyncio
import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import func, select  # noqa: E402

from app.core.security import hash_password  # noqa: E402
from app.db.session import AsyncSessionLocal  # noqa: E402
from app.models.users import User  # noqa: E402

MIN_PASSWORD_LENGTH = 8


def _read_password(required: bool) -> str | None:
    password = os.getenv("ADMIN_PASSWORD")
    if password is None:
        hint = "" if required else " (Enter — не менять)"
        password = getpass.getpass(f"Пароль{hint}: ")

    if not password and not required:
        return None

    if len(password) < MIN_PASSWORD_LENGTH:
        sys.exit(f"Пароль должен быть не короче {MIN_PASSWORD_LENGTH} символов")

    return password


async def main(email: str) -> None:
    email = email.strip().lower()

    async with AsyncSessionLocal() as db:
        res = await db.execute(select(User).where(func.lower(User.email) == email))
        user = res.scalars().first()

        password = _read_password(required=user is None)

        if user:
            user.role = "admin"
            user.is_active = True
            if password:
                user.password_hash = hash_password(password)
            action = "updated"
        else:
            db.add(User(email=email, password_hash=hash_password(password), role="admin", is_active=True))
            action = "created"

        await db.commit()

    print(f"admin {action}: {email}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("email")
    asyncio.run(main(parser.parse_args().email))
