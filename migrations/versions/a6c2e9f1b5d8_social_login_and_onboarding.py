"""social login (optional email/password, google_sub) and onboarding flag

Revision ID: a6c2e9f1b5d8
Revises: f4b8d2e6a7c3
Create Date: 2026-11-29 18:00:00

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a6c2e9f1b5d8"
down_revision: Union[str, Sequence[str], None] = "f4b8d2e6a7c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("users", "email", existing_type=sa.String(length=255), nullable=True)
    op.alter_column("users", "password_hash", existing_type=sa.String(length=255), nullable=True)
    op.add_column("users", sa.Column("google_sub", sa.String(length=64), nullable=True))
    op.create_index("ix_users_google_sub", "users", ["google_sub"], unique=True)
    op.add_column("users", sa.Column("onboarding_completed_at", sa.DateTime(), nullable=True))
    # у существующих пользователей профиль уже заполнен — онбординг им не показываем
    op.execute("UPDATE users SET onboarding_completed_at = created_at")


def downgrade() -> None:
    # старая схема требует email и пароль: аккаунтам Telegram/Google ставим
    # заглушки (войти по паролю в них будет нельзя), данные не удаляем
    op.execute("UPDATE users SET email = 'user-' || id || '@social.invalid' WHERE email IS NULL")
    op.execute("UPDATE users SET password_hash = '!' WHERE password_hash IS NULL")
    op.drop_column("users", "onboarding_completed_at")
    op.drop_index("ix_users_google_sub", table_name="users")
    op.drop_column("users", "google_sub")
    op.alter_column("users", "password_hash", existing_type=sa.String(length=255), nullable=False)
    op.alter_column("users", "email", existing_type=sa.String(length=255), nullable=False)
