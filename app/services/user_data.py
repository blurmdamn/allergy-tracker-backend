"""
Удаление данных пользователя.

Внешние ключи в БД в основном без ON DELETE CASCADE, поэтому зависимые
записи удаляются явно, в правильном порядке, в одной транзакции.
"""
from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.allergy import PatientAllergy, PatientAllergyMonth, patient_allergen, patient_symptom
from app.models.asit import AsitEvent, AsitPlan
from app.models.checkins import DailyCheckin, DailyCheckinAnswer, DailyMedicationUsage
from app.models.meds import MedicationIntakeLog, PatientMedication
from app.models.profiles import PatientProfile
from app.models.push import PushSubscription
from app.models.reminders import Reminder
from app.models.telegram import TelegramAccount
from app.models.users import User


async def delete_medication_courses(db: AsyncSession, course_ids: list[int]) -> None:
    """
    Курс удаляется вместе с журналом приёмов, напоминаниями и отметками
    в дневниках. Баллы уже сохранённых дневников не пересчитываются:
    это история самочувствия на тот день.
    """
    if not course_ids:
        return

    await db.execute(delete(MedicationIntakeLog).where(MedicationIntakeLog.patient_medication_id.in_(course_ids)))
    await db.execute(delete(DailyMedicationUsage).where(DailyMedicationUsage.patient_medication_id.in_(course_ids)))
    await db.execute(delete(Reminder).where(Reminder.patient_medication_id.in_(course_ids)))
    await db.execute(delete(PatientMedication).where(PatientMedication.id.in_(course_ids)))


async def delete_asit_plans(db: AsyncSession, plan_ids: list[int]) -> None:
    if not plan_ids:
        return

    await db.execute(delete(AsitEvent).where(AsitEvent.plan_id.in_(plan_ids)))
    await db.execute(delete(AsitPlan).where(AsitPlan.id.in_(plan_ids)))


async def delete_checkins(db: AsyncSession, checkin_ids: list[int]) -> None:
    if not checkin_ids:
        return

    await db.execute(delete(DailyCheckinAnswer).where(DailyCheckinAnswer.checkin_id.in_(checkin_ids)))
    await db.execute(delete(DailyMedicationUsage).where(DailyMedicationUsage.checkin_id.in_(checkin_ids)))
    await db.execute(delete(DailyCheckin).where(DailyCheckin.id.in_(checkin_ids)))


async def _ids(db: AsyncSession, column, where) -> list[int]:
    res = await db.execute(select(column).where(where))
    return list(res.scalars().all())


async def delete_user_account(db: AsyncSession, user_id: int) -> None:
    """Полностью удаляет пользователя и все его данные (без commit)."""
    await delete_checkins(db, await _ids(db, DailyCheckin.id, DailyCheckin.user_id == user_id))
    await db.execute(delete(Reminder).where(Reminder.user_id == user_id))
    await delete_medication_courses(
        db, await _ids(db, PatientMedication.id, PatientMedication.user_id == user_id)
    )
    await delete_asit_plans(db, await _ids(db, AsitPlan.id, AsitPlan.user_id == user_id))

    await db.execute(delete(PatientAllergyMonth).where(PatientAllergyMonth.user_id == user_id))
    await db.execute(delete(patient_allergen).where(patient_allergen.c.user_id == user_id))
    await db.execute(delete(patient_symptom).where(patient_symptom.c.user_id == user_id))
    await db.execute(delete(PatientAllergy).where(PatientAllergy.user_id == user_id))
    await db.execute(delete(PatientProfile).where(PatientProfile.user_id == user_id))
    await db.execute(delete(TelegramAccount).where(TelegramAccount.user_id == user_id))
    await db.execute(delete(PushSubscription).where(PushSubscription.user_id == user_id))
    await db.execute(delete(User).where(User.id == user_id))
