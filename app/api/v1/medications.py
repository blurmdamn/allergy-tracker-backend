from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_db
from app.models.dicts import Medication
from app.models.meds import MedicationIntakeLog, PatientMedication
from app.models.users import User
from app.schemas.meds import (
    MedicationIntakeLogCreate,
    MedicationRemindersCreate,
    MedicationIntakeLogOut,
    PatientMedicationCreate,
    PatientMedicationOut,
    PatientMedicationUpdate,
)
from app.schemas.reminders import ReminderOut
from app.services.auto_reminders import create_medication_reminders, suggest_reminder_times
from app.services.dicts import get_codes_by_ids, resolve_medication_id
from app.services.user_data import delete_medication_courses

router = APIRouter(prefix="/me/medications", tags=["Medications"])

# Поля, которые PATCH копирует в модель как есть (валидацию делает схема).
_PLAIN_UPDATE_FIELDS = (
    "dose_text",
    "times_per_day",
    "interval_hours",
    "treatment_effect",
    "started_at",
    "ended_at",
)


def _to_naive_utc(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _validate_period(item: PatientMedication) -> None:
    if item.started_at and item.ended_at and item.ended_at < item.started_at:
        raise HTTPException(
            status_code=400,
            detail="ended_at cannot be earlier than started_at",
        )


async def _get_owned_patient_medication_or_404(
    med_id: int,
    user_id: int,
    db: AsyncSession,
) -> PatientMedication:
    res = await db.execute(
        select(PatientMedication).where(
            PatientMedication.id == med_id,
            PatientMedication.user_id == user_id,
        )
    )
    item = res.scalar_one_or_none()

    if not item:
        raise HTTPException(status_code=404, detail="Medication course not found")

    return item


def _to_out(item: PatientMedication, medication_code: str | None) -> PatientMedicationOut:
    return PatientMedicationOut(
        id=item.id,
        medication_code=medication_code,
        dose_text=item.dose_text,
        times_per_day=item.times_per_day,
        interval_hours=item.interval_hours,
        treatment_effect=item.treatment_effect,
        started_at=item.started_at,
        ended_at=item.ended_at,
        is_active=item.is_active,
    )


async def _get_medication_name(medication_id: int | None, db: AsyncSession) -> str | None:
    if medication_id is None:
        return None
    res = await db.execute(select(Medication.name).where(Medication.id == medication_id))
    return res.scalar_one_or_none()


async def _serialize_patient_medication(
    item: PatientMedication,
    db: AsyncSession,
) -> PatientMedicationOut:
    codes = await get_codes_by_ids(Medication, {item.medication_id}, db)
    return _to_out(item, codes.get(item.medication_id))


@router.get("", response_model=list[PatientMedicationOut])
async def list_my_medications(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(PatientMedication, Medication.code)
        .outerjoin(Medication, Medication.id == PatientMedication.medication_id)
        .where(PatientMedication.user_id == user.id)
        .order_by(
            PatientMedication.is_active.desc(),
            PatientMedication.started_at.desc(),
            PatientMedication.id.desc(),
        )
    )

    return [_to_out(item, code) for item, code in res.tuples().all()]


@router.post("", response_model=PatientMedicationOut)
async def create_my_medication(
    payload: PatientMedicationCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    medication_id = await resolve_medication_id(payload.medication_code, db)
    if medication_id is None:
        raise HTTPException(status_code=400, detail="medication_code is required")

    item = PatientMedication(
        user_id=user.id,
        medication_id=medication_id,
        dose_text=payload.dose_text,
        times_per_day=payload.times_per_day,
        interval_hours=payload.interval_hours,
        treatment_effect=payload.treatment_effect,
        started_at=payload.started_at,
        ended_at=payload.ended_at,
        is_active=True,
    )
    _validate_period(item)

    db.add(item)
    await db.flush()

    if payload.reminder_times:
        await create_medication_reminders(
            db,
            user=user,
            course=item,
            medication_name=await _get_medication_name(item.medication_id, db),
            times=payload.reminder_times,
        )

    await db.commit()
    await db.refresh(item)

    return _to_out(item, payload.medication_code)


@router.get("/{med_id}", response_model=PatientMedicationOut)
async def get_my_medication(
    med_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    item = await _get_owned_patient_medication_or_404(med_id=med_id, user_id=user.id, db=db)
    return await _serialize_patient_medication(item, db)


@router.patch("/{med_id}", response_model=PatientMedicationOut)
async def update_my_medication(
    med_id: int,
    payload: PatientMedicationUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    item = await _get_owned_patient_medication_or_404(med_id=med_id, user_id=user.id, db=db)
    update_data = payload.model_dump(exclude_unset=True)

    if "medication_code" in update_data:
        medication_id = await resolve_medication_id(update_data["medication_code"], db)
        if medication_id is None:
            # medication_id в БД NOT NULL — очистить препарат у курса нельзя
            raise HTTPException(status_code=400, detail="medication_code cannot be empty")
        item.medication_id = medication_id

    for field in _PLAIN_UPDATE_FIELDS:
        if field in update_data:
            setattr(item, field, update_data[field])

    # is_active в БД NOT NULL: явный null трактуем как "не менять"
    if update_data.get("is_active") is not None:
        item.is_active = update_data["is_active"]

    _validate_period(item)

    await db.commit()
    await db.refresh(item)

    return await _serialize_patient_medication(item, db)


@router.delete("/{med_id}")
async def delete_my_medication(
    med_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Удаляет курс вместе с журналом приёмов и напоминаниями."""
    await _get_owned_patient_medication_or_404(med_id=med_id, user_id=user.id, db=db)

    await delete_medication_courses(db, [med_id])
    await db.commit()

    return {"message": "Medication course deleted"}


@router.post("/{med_id}/reminders", response_model=list[ReminderOut])
async def create_my_medication_reminders(
    med_id: int,
    payload: MedicationRemindersCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Создаёт ежедневные напоминания о приёме для курса.
    Без times время подбирается по схеме приёма (например, 2 раза в день -> 09:00 и 21:00).
    Время, на которое напоминание уже есть, пропускается.
    """
    item = await _get_owned_patient_medication_or_404(med_id=med_id, user_id=user.id, db=db)

    times = payload.times or suggest_reminder_times(item.times_per_day, item.interval_hours)
    created = await create_medication_reminders(
        db,
        user=user,
        course=item,
        medication_name=await _get_medication_name(item.medication_id, db),
        times=times,
    )

    await db.commit()
    for reminder in created:
        await db.refresh(reminder)

    return [ReminderOut.model_validate(reminder) for reminder in created]


@router.get("/{med_id}/logs", response_model=list[MedicationIntakeLogOut])
async def list_my_medication_logs(
    med_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _get_owned_patient_medication_or_404(med_id=med_id, user_id=user.id, db=db)

    res = await db.execute(
        select(MedicationIntakeLog)
        .where(MedicationIntakeLog.patient_medication_id == med_id)
        .order_by(
            MedicationIntakeLog.logged_at.desc(),
            MedicationIntakeLog.id.desc(),
        )
    )

    return [MedicationIntakeLogOut.model_validate(log) for log in res.scalars().all()]


@router.post("/{med_id}/logs", response_model=MedicationIntakeLogOut)
async def create_my_medication_log(
    med_id: int,
    payload: MedicationIntakeLogCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _get_owned_patient_medication_or_404(med_id=med_id, user_id=user.id, db=db)

    log = MedicationIntakeLog(
        patient_medication_id=med_id,
        dose_taken=payload.dose_taken,
        effect=payload.effect,
        note=payload.note,
    )

    if payload.intake_date is not None:
        log.logged_at = _to_naive_utc(payload.intake_date)

    db.add(log)
    await db.commit()
    await db.refresh(log)

    return MedicationIntakeLogOut.model_validate(log)
