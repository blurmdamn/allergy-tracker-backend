from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_db
from app.models.asit import AsitEvent, AsitPlan
from app.models.dicts import Allergen, Medication
from app.models.users import User
from app.schemas.asit import (
    AsitEventCreate,
    AsitEventOut,
    AsitEventUpdate,
    AsitPlanCreate,
    AsitPlanOut,
    AsitPlanUpdate,
)
from app.services.dicts import get_codes_by_ids, resolve_allergen_id, resolve_medication_id
from app.services.user_data import delete_asit_plans

router = APIRouter(prefix="/me/asit", tags=["ASIT"])

ALLOWED_REGIMENS = ("conventional", "daily", "accelerated")
ALLOWED_EVENT_STATUSES = ("planned", "done", "skipped", "rescheduled")


def _validate_regimen(value: str) -> None:
    if value not in ALLOWED_REGIMENS:
        raise HTTPException(
            status_code=400,
            detail=f"regimen must be one of: {', '.join(ALLOWED_REGIMENS)}",
        )


def _validate_interval_days(value: int) -> None:
    if value < 1:
        raise HTTPException(status_code=400, detail="interval_days must be >= 1")


def _validate_event_status(value: str) -> None:
    if value not in ALLOWED_EVENT_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"status must be one of: {', '.join(ALLOWED_EVENT_STATUSES)}",
        )


async def _get_owned_plan_or_404(
    plan_id: int,
    user_id: int,
    db: AsyncSession,
) -> AsitPlan:
    res = await db.execute(
        select(AsitPlan).where(
            AsitPlan.id == plan_id,
            AsitPlan.user_id == user_id,
        )
    )
    plan = res.scalar_one_or_none()
    if not plan:
        raise HTTPException(status_code=404, detail="ASIT plan not found")
    return plan


async def _get_owned_event_or_404(
    event_id: int,
    user_id: int,
    db: AsyncSession,
) -> AsitEvent:
    res = await db.execute(
        select(AsitEvent)
        .join(AsitPlan, AsitPlan.id == AsitEvent.plan_id)
        .where(
            AsitEvent.id == event_id,
            AsitPlan.user_id == user_id,
        )
    )
    event = res.scalar_one_or_none()
    if not event:
        raise HTTPException(status_code=404, detail="ASIT event not found")
    return event


async def _serialize_plans(plans: list[AsitPlan], db: AsyncSession) -> list[AsitPlanOut]:
    # два запроса на весь список вместо двух запросов на каждый план
    allergen_codes = await get_codes_by_ids(Allergen, {p.target_allergen_id for p in plans}, db)
    medication_codes = await get_codes_by_ids(Medication, {p.medication_id for p in plans}, db)

    return [
        AsitPlanOut(
            id=plan.id,
            regimen=plan.regimen,
            target_allergen_code=allergen_codes.get(plan.target_allergen_id),
            medication_code=medication_codes.get(plan.medication_id),
            interval_days=plan.interval_days,
            dose_unit=plan.dose_unit,
            started_at=plan.started_at,
            is_active=plan.is_active,
        )
        for plan in plans
    ]


async def _serialize_plan(plan: AsitPlan, db: AsyncSession) -> AsitPlanOut:
    return (await _serialize_plans([plan], db))[0]


@router.get("/plans", response_model=list[AsitPlanOut])
async def list_my_asit_plans(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(AsitPlan)
        .where(AsitPlan.user_id == user.id)
        .order_by(AsitPlan.is_active.desc(), AsitPlan.created_at.desc(), AsitPlan.id.desc())
    )
    return await _serialize_plans(list(res.scalars().all()), db)


@router.post("/plans", response_model=AsitPlanOut)
async def create_my_asit_plan(
    payload: AsitPlanCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _validate_regimen(payload.regimen)
    if payload.interval_days is not None:
        _validate_interval_days(payload.interval_days)

    plan = AsitPlan(
        user_id=user.id,
        regimen=payload.regimen,
        target_allergen_id=await resolve_allergen_id(payload.target_allergen_code, db),
        medication_id=await resolve_medication_id(payload.medication_code, db),
        interval_days=payload.interval_days,
        dose_unit=payload.dose_unit,
        started_at=payload.started_at,
        is_active=True,
    )
    db.add(plan)
    await db.commit()
    await db.refresh(plan)

    return await _serialize_plan(plan, db)


@router.get("/plans/{plan_id}", response_model=AsitPlanOut)
async def get_my_asit_plan(
    plan_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    plan = await _get_owned_plan_or_404(plan_id=plan_id, user_id=user.id, db=db)
    return await _serialize_plan(plan, db)


@router.patch("/plans/{plan_id}", response_model=AsitPlanOut)
async def update_my_asit_plan(
    plan_id: int,
    payload: AsitPlanUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    plan = await _get_owned_plan_or_404(plan_id=plan_id, user_id=user.id, db=db)

    if payload.regimen is not None:
        _validate_regimen(payload.regimen)
        plan.regimen = payload.regimen

    if payload.interval_days is not None:
        _validate_interval_days(payload.interval_days)
        plan.interval_days = payload.interval_days

    if payload.dose_unit is not None:
        plan.dose_unit = payload.dose_unit

    if payload.started_at is not None:
        plan.started_at = payload.started_at

    if payload.is_active is not None:
        plan.is_active = payload.is_active

    if payload.target_allergen_code is not None:
        plan.target_allergen_id = await resolve_allergen_id(payload.target_allergen_code, db)

    if payload.medication_code is not None:
        plan.medication_id = await resolve_medication_id(payload.medication_code, db)

    await db.commit()
    await db.refresh(plan)

    return await _serialize_plan(plan, db)


@router.get("/plans/{plan_id}/events", response_model=list[AsitEventOut])
async def list_my_asit_plan_events(
    plan_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _get_owned_plan_or_404(plan_id=plan_id, user_id=user.id, db=db)

    res = await db.execute(
        select(AsitEvent)
        .where(AsitEvent.plan_id == plan_id)
        .order_by(AsitEvent.planned_date.asc(), AsitEvent.id.asc())
    )
    return [AsitEventOut.model_validate(event) for event in res.scalars().all()]


@router.post("/plans/{plan_id}/events", response_model=AsitEventOut)
async def create_my_asit_event(
    plan_id: int,
    payload: AsitEventCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _get_owned_plan_or_404(plan_id=plan_id, user_id=user.id, db=db)

    event = AsitEvent(
        plan_id=plan_id,
        planned_date=payload.planned_date,
        dose_value=payload.dose_value,
        note=payload.note,
        status="planned",
    )
    db.add(event)
    await db.commit()
    await db.refresh(event)

    return AsitEventOut.model_validate(event)


@router.patch("/events/{event_id}", response_model=AsitEventOut)
async def update_my_asit_event(
    event_id: int,
    payload: AsitEventUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    event = await _get_owned_event_or_404(event_id=event_id, user_id=user.id, db=db)

    if payload.status is not None:
        _validate_event_status(payload.status)
        event.status = payload.status

    if payload.planned_date is not None:
        event.planned_date = payload.planned_date

    if payload.actual_date is not None:
        event.actual_date = payload.actual_date

    if payload.dose_value is not None:
        event.dose_value = payload.dose_value

    if payload.note is not None:
        event.note = payload.note

    await db.commit()
    await db.refresh(event)

    return AsitEventOut.model_validate(event)


@router.delete("/plans/{plan_id}")
async def delete_my_asit_plan(
    plan_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Удаляет план вместе со всеми его событиями."""
    await _get_owned_plan_or_404(plan_id=plan_id, user_id=user.id, db=db)

    await delete_asit_plans(db, [plan_id])
    await db.commit()

    return {"message": "ASIT plan deleted"}


@router.delete("/events/{event_id}")
async def delete_my_asit_event(
    event_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    event = await _get_owned_event_or_404(event_id=event_id, user_id=user.id, db=db)

    await db.delete(event)
    await db.commit()

    return {"message": "ASIT event deleted"}
