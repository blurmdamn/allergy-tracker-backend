from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.dicts import Allergen, Medication

DictModel = type[Allergen] | type[Medication]


async def resolve_code_to_id(
    model: DictModel,
    code: str | None,
    db: AsyncSession,
    *,
    label: str,
) -> int | None:
    """code справочника -> id; пустой code -> None; неизвестный -> 400."""
    if not code:
        return None

    res = await db.execute(select(model.id).where(model.code == code))
    item_id = res.scalar_one_or_none()

    if item_id is None:
        raise HTTPException(status_code=400, detail=f"Unknown {label} code: {code}")

    return item_id


async def get_codes_by_ids(
    model: DictModel,
    ids: set[int | None],
    db: AsyncSession,
) -> dict[int, str]:
    """Один запрос на пачку id вместо запроса на каждую запись."""
    ids = {i for i in ids if i is not None}
    if not ids:
        return {}

    res = await db.execute(select(model.id, model.code).where(model.id.in_(ids)))
    return dict(res.tuples().all())


async def resolve_allergen_id(code: str | None, db: AsyncSession) -> int | None:
    return await resolve_code_to_id(Allergen, code, db, label="allergen")


async def resolve_medication_id(code: str | None, db: AsyncSession) -> int | None:
    return await resolve_code_to_id(Medication, code, db, label="medication")
