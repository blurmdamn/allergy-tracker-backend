from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import rate_limit
from app.core.deps import get_current_user, get_db
from app.core.security import verify_password
from app.models.allergy import PatientAllergy, PatientAllergyMonth, patient_allergen, patient_symptom
from app.models.asit import AsitEvent, AsitPlan
from app.models.checkins import CheckinQuestion, DailyCheckin, DailyCheckinAnswer, DailyMedicationUsage
from app.models.dicts import Allergen, Medication, Symptom
from app.models.meds import MedicationIntakeLog, PatientMedication
from app.models.profiles import PatientProfile
from app.models.reminders import Reminder
from app.models.telegram import TelegramAccount
from app.models.users import User
from app.schemas.users import PasswordConfirmRequest
from app.services.user_data import delete_user_account

router = APIRouter(prefix="/me", tags=["Account"])

EXPORT_FORMAT_VERSION = 1


def _row(obj: Any, *exclude: str) -> dict[str, Any]:
    return {
        column.key: getattr(obj, column.key)
        for column in obj.__table__.columns
        if column.key not in exclude
    }


async def _all(db: AsyncSession, stmt) -> list:
    return list((await db.execute(stmt)).scalars().all())


@router.get("/export")
async def export_my_data(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Все данные пользователя одним JSON-файлом."""
    profile = await db.get(PatientProfile, user.id)
    allergy = await db.get(PatientAllergy, user.id)

    months = await _all(
        db,
        select(PatientAllergyMonth.month_no)
        .where(PatientAllergyMonth.user_id == user.id)
        .order_by(PatientAllergyMonth.month_no),
    )
    allergens = await _all(
        db,
        select(Allergen.code)
        .join(patient_allergen, patient_allergen.c.allergen_id == Allergen.id)
        .where(patient_allergen.c.user_id == user.id),
    )
    symptoms = await _all(
        db,
        select(Symptom.code)
        .join(patient_symptom, patient_symptom.c.symptom_id == Symptom.id)
        .where(patient_symptom.c.user_id == user.id),
    )

    courses_res = await db.execute(
        select(PatientMedication, Medication.code, Medication.name)
        .join(Medication, Medication.id == PatientMedication.medication_id)
        .where(PatientMedication.user_id == user.id)
        .order_by(PatientMedication.id)
    )
    course_rows = courses_res.tuples().all()
    course_ids = [course.id for course, *_ in course_rows]

    logs = await _all(
        db,
        select(MedicationIntakeLog)
        .where(MedicationIntakeLog.patient_medication_id.in_(course_ids))
        .order_by(MedicationIntakeLog.logged_at),
    ) if course_ids else []
    logs_by_course: dict[int, list] = {}
    for log in logs:
        logs_by_course.setdefault(log.patient_medication_id, []).append(_row(log, "patient_medication_id"))

    plans = await _all(db, select(AsitPlan).where(AsitPlan.user_id == user.id).order_by(AsitPlan.id))
    plan_ids = [plan.id for plan in plans]
    events = await _all(
        db, select(AsitEvent).where(AsitEvent.plan_id.in_(plan_ids)).order_by(AsitEvent.planned_date)
    ) if plan_ids else []

    checkins = await _all(
        db, select(DailyCheckin).where(DailyCheckin.user_id == user.id).order_by(DailyCheckin.checkin_date)
    )
    checkin_ids = [c.id for c in checkins]
    answers_by_checkin: dict[int, list] = {}
    usage_by_checkin: dict[int, list] = {}
    if checkin_ids:
        answers_res = await db.execute(
            select(DailyCheckinAnswer, CheckinQuestion.code)
            .join(CheckinQuestion, CheckinQuestion.id == DailyCheckinAnswer.question_id)
            .where(DailyCheckinAnswer.checkin_id.in_(checkin_ids))
        )
        for answer, code in answers_res.tuples().all():
            answers_by_checkin.setdefault(answer.checkin_id, []).append(
                {"question_code": code, **_row(answer, "id", "checkin_id", "question_id")}
            )
        for usage in await _all(
            db, select(DailyMedicationUsage).where(DailyMedicationUsage.checkin_id.in_(checkin_ids))
        ):
            usage_by_checkin.setdefault(usage.checkin_id, []).append(_row(usage, "id", "checkin_id"))

    reminders = await _all(db, select(Reminder).where(Reminder.user_id == user.id).order_by(Reminder.id))
    telegram = (
        await db.execute(select(TelegramAccount).where(TelegramAccount.user_id == user.id))
    ).scalar_one_or_none()

    data = {
        "format_version": EXPORT_FORMAT_VERSION,
        "exported_at": datetime.now(timezone.utc),
        "user": {
            "id": user.id,
            "email": user.email,
            "timezone": user.timezone,
            "created_at": user.created_at,
        },
        "profile": _row(profile, "user_id") if profile else None,
        "allergy": {
            **(_row(allergy, "user_id") if allergy else {}),
            "active_months": months,
            "allergen_codes": allergens,
            "symptom_codes": symptoms,
        },
        "medication_courses": [
            {
                **_row(course, "user_id", "medication_id"),
                "medication_code": code,
                "medication_name": name,
                "intake_logs": logs_by_course.get(course.id, []),
            }
            for course, code, name in course_rows
        ],
        "asit_plans": [
            {
                **_row(plan, "user_id"),
                "events": [_row(e, "plan_id") for e in events if e.plan_id == plan.id],
            }
            for plan in plans
        ],
        "checkins": [
            {
                **_row(c, "user_id"),
                "answers": answers_by_checkin.get(c.id, []),
                "medication_usage": usage_by_checkin.get(c.id, []),
            }
            for c in checkins
        ],
        "reminders": [_row(r, "user_id") for r in reminders],
        "telegram": (
            {"username": telegram.username, "linked_at": telegram.linked_at, "is_linked": telegram.chat_id is not None}
            if telegram
            else None
        ),
    }

    filename = f"allergy-tracker-export-{datetime.now(timezone.utc):%Y%m%d}.json"
    return JSONResponse(
        content=jsonable_encoder(data),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/onboarding/complete")
async def complete_onboarding(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if user.onboarding_completed_at is None:
        user.onboarding_completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await db.commit()
    return {"message": "Onboarding completed"}


@router.post("/delete")
async def delete_my_account(
    payload: PasswordConfirmRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Безвозвратно удаляет аккаунт и все данные. Нужно подтвердить паролем."""
    if user.password_hash:
        rate_limit.password_check_by_user.check(str(user.id))

        if not payload.password or not verify_password(payload.password, user.password_hash):
            rate_limit.password_check_by_user.record(str(user.id))
            raise HTTPException(status_code=400, detail="Password is incorrect")
    elif not payload.confirm:
        # аккаунт без пароля (Telegram/Google) — нужно явное подтверждение
        raise HTTPException(status_code=400, detail="Confirmation is required")

    user_id = user.id
    db.expunge(user)
    await delete_user_account(db, user_id)
    await db.commit()

    return {"message": "Account deleted"}
