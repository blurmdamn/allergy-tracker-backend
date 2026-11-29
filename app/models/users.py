from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.timezones import DEFAULT_TIMEZONE
from app.db.base import Base


class User(Base):
    """
    Основной пользователь системы.
    Сейчас приложение ориентировано на personal tracker,
    поэтому публичная регистрация разрешает только роль patient.
    """
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('patient', 'admin')", name="ck_users_role"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))

    role: Mapped[str] = mapped_column(String(16), default="patient", index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    # IANA-зона, например "Asia/Almaty": по ней считаются "сегодня"
    # и время отправки напоминаний
    timezone: Mapped[str] = mapped_column(
        String(64),
        default=DEFAULT_TIMEZONE,
        server_default=DEFAULT_TIMEZONE,
    )

    # язык Telegram-бота: ru | en | kk
    language: Mapped[str] = mapped_column(String(8), default="ru", server_default="ru")

    # общий выключатель напоминаний (пауза, не удаляя сами напоминания)
    notifications_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
