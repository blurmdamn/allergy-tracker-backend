from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_db
from app.core.timezones import to_local_naive
from app.models.meds import PatientMedication
from app.models.reminders import Reminder
from app.models.users import User
from app.schemas.reminders import ReminderCreate, ReminderOut, ReminderUpdate

router = APIRouter(prefix="/me/reminders", tags=["Reminders"])

ALLOWED_TYPES = ("daily_checkin", "medication", "asit_visit", "questionnaire", "custom")
ALLOWED_REPEAT_TYPES = ("none", "daily", "weekly", "monthly")


async def _get_owned_reminder_or_404(
    reminder_id: int,
    user_id: int,
    db: AsyncSession,
) -> Reminder:
    res = await db.execute(
        select(Reminder).where(
            Reminder.id == reminder_id,
            Reminder.user_id == user_id,
        )
    )
    reminder = res.scalar_one_or_none()

    if not reminder:
        raise HTTPException(status_code=404, detail="Reminder not found")

    return reminder


def _validate_type(value: str) -> None:
    if value not in ALLOWED_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"type must be one of: {', '.join(ALLOWED_TYPES)}",
        )


def _validate_repeat_type(value: str) -> None:
    if value not in ALLOWED_REPEAT_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"repeat_type must be one of: {', '.join(ALLOWED_REPEAT_TYPES)}",
        )


async def _validate_medication_link(
    reminder_type: str,
    patient_medication_id: int | None,
    user_id: int,
    db: AsyncSession,
) -> None:
    if reminder_type == "medication" and patient_medication_id is None:
        raise HTTPException(
            status_code=400,
            detail="patient_medication_id is required for type 'medication'",
        )

    if patient_medication_id is None:
        return

    res = await db.execute(
        select(PatientMedication.id).where(
            PatientMedication.id == patient_medication_id,
            PatientMedication.user_id == user_id,
        )
    )
    if res.scalar_one_or_none() is None:
        raise HTTPException(
            status_code=400,
            detail=f"Medication course {patient_medication_id} does not belong to current user",
        )


@router.get("", response_model=list[ReminderOut])
async def list_my_reminders(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(Reminder)
        .where(Reminder.user_id == user.id)
        .order_by(
            Reminder.is_active.desc(),
            Reminder.scheduled_at.asc().nullslast(),
            Reminder.id.desc(),
        )
    )

    return [ReminderOut.model_validate(reminder) for reminder in res.scalars().all()]


@router.post("", response_model=ReminderOut)
async def create_my_reminder(
    payload: ReminderCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _validate_type(payload.type)
    _validate_repeat_type(payload.repeat_type)

    # ссылка на курс имеет смысл только у напоминаний о лекарстве
    medication_id = payload.patient_medication_id if payload.type == "medication" else None
    await _validate_medication_link(payload.type, medication_id, user.id, db)

    reminder = Reminder(
        user_id=user.id,
        type=payload.type,
        repeat_type=payload.repeat_type,
        message=payload.message,
        scheduled_at=to_local_naive(payload.scheduled_at, user.timezone),
        active_months=payload.active_months,
        patient_medication_id=medication_id,
        is_active=True,
        sent_at=None,
    )

    db.add(reminder)
    await db.commit()
    await db.refresh(reminder)

    return ReminderOut.model_validate(reminder)


@router.get("/{reminder_id}", response_model=ReminderOut)
async def get_my_reminder(
    reminder_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    reminder = await _get_owned_reminder_or_404(reminder_id=reminder_id, user_id=user.id, db=db)
    return ReminderOut.model_validate(reminder)


@router.patch("/{reminder_id}", response_model=ReminderOut)
async def update_my_reminder(
    reminder_id: int,
    payload: ReminderUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    reminder = await _get_owned_reminder_or_404(reminder_id=reminder_id, user_id=user.id, db=db)

    if payload.type is not None:
        _validate_type(payload.type)
        reminder.type = payload.type

    if payload.repeat_type is not None:
        _validate_repeat_type(payload.repeat_type)
        reminder.repeat_type = payload.repeat_type

    if "patient_medication_id" in payload.model_fields_set:
        reminder.patient_medication_id = payload.patient_medication_id

    if reminder.type != "medication":
        reminder.patient_medication_id = None

    await _validate_medication_link(reminder.type, reminder.patient_medication_id, user.id, db)

    if payload.message is not None:
        reminder.message = payload.message

    if payload.scheduled_at is not None:
        reminder.scheduled_at = to_local_naive(payload.scheduled_at, user.timezone)
        # новое расписание отменяет "отложить"
        reminder.snoozed_until = None

        # Для одноразового после переноса снова разрешаем отправку.
        # Для повторяемых sent_at остаётся как "последняя успешная отправка".
        if reminder.repeat_type == "none":
            reminder.sent_at = None

    # Важно: здесь проверяем именно field_set, чтобы можно было очистить active_months = None.
    if "active_months" in payload.model_fields_set:
        reminder.active_months = payload.active_months

    if payload.is_active is not None:
        reminder.is_active = payload.is_active

        # Если пользователь снова включает одноразовое напоминание,
        # разрешаем ему отправиться повторно в указанное scheduled_at.
        if payload.is_active and reminder.repeat_type == "none":
            reminder.sent_at = None

    if payload.sent_at is not None:
        reminder.sent_at = to_local_naive(payload.sent_at, user.timezone)

    await db.commit()
    await db.refresh(reminder)

    return ReminderOut.model_validate(reminder)


@router.delete("/{reminder_id}")
async def delete_my_reminder(
    reminder_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    reminder = await _get_owned_reminder_or_404(reminder_id=reminder_id, user_id=user.id, db=db)

    await db.delete(reminder)
    await db.commit()

    return {"message": "Reminder deleted"}
