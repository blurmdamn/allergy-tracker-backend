import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import rate_limit
from app.core.config import settings
from app.core.deps import get_current_user, get_db
from app.core.emails import send_email
from app.core.security import (
    PASSWORD_RESET_TOKEN_TYPE,
    REFRESH_TOKEN_TYPE,
    InvalidTokenError,
    create_access_token,
    create_password_reset_token,
    create_refresh_token,
    decode_token,
    hash_password,
    password_fingerprint,
    verify_password,
    verify_password_dummy,
)
from app.core.timezones import DEFAULT_TIMEZONE
from app.models.users import User
from app.schemas.users import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    RefreshRequest,
    ResetPasswordRequest,
    TokenPair,
    UserLogin,
    UserOut,
    UserRegister,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Auth"])


def _normalize_email(email: str) -> str:
    return email.strip().lower()


async def _get_user_by_email(db: AsyncSession, email: str) -> User | None:
    # Сравнение без учёта регистра: старые аккаунты могли быть
    # зарегистрированы с заглавными буквами в email.
    res = await db.execute(
        select(User).where(func.lower(User.email) == _normalize_email(email))
    )
    return res.scalars().first()


def _issue_tokens(user: User) -> TokenPair:
    return TokenPair(
        access_token=create_access_token(user_id=user.id, role=user.role),
        refresh_token=create_refresh_token(
            user_id=user.id,
            role=user.role,
            password_hash=user.password_hash,
        ),
    )


def _user_out(user: User) -> UserOut:
    return UserOut(id=user.id, email=user.email, role=user.role, timezone=user.timezone)


@router.post("/register", response_model=UserOut)
async def register(payload: UserRegister, request: Request, db: AsyncSession = Depends(get_db)):
    rate_limit.register_by_ip.hit(rate_limit.client_ip(request))

    if payload.role != "patient":
        raise HTTPException(status_code=400, detail="Only role 'patient' is allowed")

    if await _get_user_by_email(db, payload.email):
        raise HTTPException(status_code=400, detail="Email already registered")

    user = User(
        email=_normalize_email(payload.email),
        password_hash=hash_password(payload.password),
        role="patient",
        is_active=True,
        timezone=payload.timezone or DEFAULT_TIMEZONE,
    )
    db.add(user)

    try:
        await db.commit()
    except IntegrityError:
        # параллельная регистрация того же email
        await db.rollback()
        raise HTTPException(status_code=400, detail="Email already registered")

    await db.refresh(user)
    return _user_out(user)


@router.post("/login", response_model=TokenPair)
async def login(payload: UserLogin, request: Request, db: AsyncSession = Depends(get_db)):
    email_key = _normalize_email(payload.email)

    rate_limit.login_by_ip.hit(rate_limit.client_ip(request))
    # после 5 неудачных попыток вход в этот аккаунт блокируется на 15 минут
    rate_limit.failed_login_by_email.check(email_key)

    user = await _get_user_by_email(db, payload.email)

    if not user:
        verify_password_dummy(payload.password)
        rate_limit.failed_login_by_email.record(email_key)
        raise HTTPException(status_code=401, detail="Invalid credentials")

    if not verify_password(payload.password, user.password_hash) or not user.is_active:
        rate_limit.failed_login_by_email.record(email_key)
        raise HTTPException(status_code=401, detail="Invalid credentials")

    rate_limit.failed_login_by_email.reset(email_key)
    return _issue_tokens(user)


@router.post("/refresh", response_model=TokenPair)
async def refresh(payload: RefreshRequest, request: Request, db: AsyncSession = Depends(get_db)):
    rate_limit.refresh_by_ip.hit(rate_limit.client_ip(request))
    invalid = HTTPException(status_code=401, detail="Invalid refresh token")

    try:
        user_id, data = decode_token(payload.refresh_token, REFRESH_TOKEN_TYPE)
    except InvalidTokenError:
        raise invalid

    user = await db.get(User, user_id)
    if not user or not user.is_active:
        raise invalid

    # пароль сменили после выдачи токена — нужно войти заново
    if data.get("pwd") != password_fingerprint(user.password_hash):
        raise invalid

    return _issue_tokens(user)


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)):
    return _user_out(user)


@router.post("/change-password", response_model=TokenPair)
async def change_password(
    payload: ChangePasswordRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Меняет пароль и возвращает новую пару токенов.
    Refresh-токены, выданные до смены пароля (другие устройства), перестают работать.
    """
    rate_limit.password_check_by_user.check(str(user.id))

    if not verify_password(payload.current_password, user.password_hash):
        rate_limit.password_check_by_user.record(str(user.id))
        raise HTTPException(status_code=400, detail="Current password is incorrect")

    if payload.new_password == payload.current_password:
        raise HTTPException(status_code=400, detail="New password must differ from the current one")

    user.password_hash = hash_password(payload.new_password)
    await db.commit()

    return _issue_tokens(user)


@router.post("/forgot-password")
async def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    generic_resp = {"message": "If the email exists, a reset link was sent"}

    rate_limit.forgot_password_by_ip.hit(rate_limit.client_ip(request))
    rate_limit.forgot_password_by_email.hit(_normalize_email(payload.email))

    user = await _get_user_by_email(db, payload.email)
    if not user or not user.is_active:
        return generic_resp

    token = create_password_reset_token(user.id, user.password_hash)
    reset_link = f"{settings.FRONTEND_BASE_URL.rstrip('/')}/reset-password?token={token}"

    try:
        await send_email(
            to_email=user.email,
            subject="Сброс пароля — Allergy Tracker",
            html=f"""
            <p>Вы запросили сброс пароля.</p>
            <p>Ссылка действительна ограниченное время.</p>
            <p><a href="{reset_link}">Сбросить пароль</a></p>
            <p>Если это были не вы — просто игнорируйте письмо.</p>
            """,
            text=f"Сброс пароля: {reset_link}",
        )
    except Exception:
        # Ответ не должен отличаться, иначе по ошибке можно понять, что email существует.
        logger.exception("Failed to send password reset email to user_id=%s", user.id)

    return generic_resp


@router.post("/reset-password")
async def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    rate_limit.reset_password_by_ip.hit(rate_limit.client_ip(request))
    invalid = HTTPException(status_code=400, detail="Invalid or expired token")

    try:
        user_id, data = decode_token(payload.token, PASSWORD_RESET_TOKEN_TYPE)
    except InvalidTokenError:
        raise invalid

    user = await db.get(User, user_id)
    if not user or not user.is_active:
        raise invalid

    # токен одноразовый: после смены пароля отпечаток не совпадёт
    if data.get("pwd") != password_fingerprint(user.password_hash):
        raise invalid

    user.password_hash = hash_password(payload.new_password)
    await db.commit()

    rate_limit.failed_login_by_email.reset(_normalize_email(user.email))

    return {"message": "Password successfully updated"}
