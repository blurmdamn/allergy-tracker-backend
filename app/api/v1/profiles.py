from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_db
from app.models.profiles import PatientProfile
from app.models.users import User
from app.schemas.profiles import ProfileOut, ProfileUpdate

router = APIRouter(prefix="/me", tags=["Me"])


def _profile_out(user: User, profile: PatientProfile | None) -> ProfileOut:
    return ProfileOut(
        full_name=profile.full_name if profile else None,
        birth_date=profile.birth_date if profile else None,
        sex=profile.sex if profile else None,
        timezone=user.timezone,
    )


@router.get("/profile", response_model=ProfileOut)
async def get_my_profile(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # профиль может быть ещё не создан — тогда поля пустые
    profile = await db.get(PatientProfile, user.id)
    return _profile_out(user, profile)


@router.put("/profile", response_model=ProfileOut)
async def update_my_profile(
    payload: ProfileUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    profile = await db.get(PatientProfile, user.id)

    if not profile:
        profile = PatientProfile(user_id=user.id)
        db.add(profile)

    # обновляем только то, что пришло (None = "не менять")
    if payload.full_name is not None:
        profile.full_name = payload.full_name
    if payload.birth_date is not None:
        profile.birth_date = payload.birth_date
    if payload.sex is not None:
        profile.sex = payload.sex
    if payload.timezone is not None:
        user.timezone = payload.timezone

    await db.commit()
    await db.refresh(profile)

    return _profile_out(user, profile)
