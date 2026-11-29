from pydantic import BaseModel, EmailStr, Field, field_validator

from app.core.security import validate_password_strength
from app.schemas.profiles import validate_timezone_name


class UserOut(BaseModel):
    id: int
    email: EmailStr | None = None
    role: str
    timezone: str
    language: str = "ru"
    # false — аккаунт создан через Telegram/Google, пароль можно задать в профиле
    has_password: bool = True
    onboarding_completed: bool = True


class UserRegister(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)
    role: str = "patient"
    timezone: str | None = Field(default=None, description="IANA, например Asia/Almaty")

    _check_timezone = field_validator("timezone")(validate_timezone_name)
    _check_password = field_validator("password")(validate_password_strength)


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RegisterOut(UserOut):
    """Пользователь и сразу токены: после регистрации отдельный вход не нужен."""
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class SocialLoginOut(TokenPair):
    is_new_user: bool = False


class SocialSignupExtras(BaseModel):
    """Настройки для нового аккаунта (если аккаунт уже есть — игнорируются)."""
    timezone: str | None = None
    language: str | None = Field(default=None, pattern="^(ru|en|kk)$")

    _check_timezone = field_validator("timezone")(validate_timezone_name)


class TelegramLoginRequest(SocialSignupExtras):
    """Данные из Telegram Login Widget как есть."""
    id: int
    first_name: str | None = None
    last_name: str | None = None
    username: str | None = None
    photo_url: str | None = None
    auth_date: int
    hash: str


class GoogleLoginRequest(SocialSignupExtras):
    credential: str = Field(description="ID token из Google Identity Services")


class AuthProvidersOut(BaseModel):
    google_client_id: str | None = None
    telegram_bot_username: str | None = None
    # числовой id бота (первая часть токена до ":") — публичный, нужен для окна входа Telegram
    telegram_bot_id: int | None = None


class RefreshRequest(BaseModel):
    refresh_token: str


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str = Field(min_length=8)

    _check_password = field_validator("new_password")(validate_password_strength)


class ChangePasswordRequest(BaseModel):
    # не нужен, если пароля ещё нет (аккаунт через Telegram/Google)
    current_password: str | None = None
    new_password: str = Field(min_length=8)

    _check_password = field_validator("new_password")(validate_password_strength)


class PasswordConfirmRequest(BaseModel):
    password: str | None = None
    # для аккаунтов без пароля — явное подтверждение
    confirm: bool = False
