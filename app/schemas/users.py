from pydantic import BaseModel, EmailStr, Field, field_validator

from app.schemas.profiles import validate_timezone_name


class UserOut(BaseModel):
    id: int
    email: EmailStr
    role: str
    timezone: str


class UserRegister(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)
    role: str = "patient"
    timezone: str | None = Field(default=None, description="IANA, например Asia/Almaty")

    _check_timezone = field_validator("timezone")(validate_timezone_name)


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshRequest(BaseModel):
    refresh_token: str


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str = Field(min_length=8)
