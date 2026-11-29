from datetime import date, datetime, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


TreatmentEffect = Literal["good", "partial", "none"]


class PatientMedicationCreate(BaseModel):
    medication_code: str
    started_at: date | None = None
    ended_at: date | None = None
    dose_text: str | None = Field(default=None, max_length=64)
    times_per_day: int | None = Field(default=None, ge=0)
    interval_hours: int | None = Field(default=None, ge=0)
    treatment_effect: TreatmentEffect | None = None
    reminder_times: list[time] | None = Field(
        default=None,
        max_length=12,
        description="Сразу создать ежедневные напоминания на это время (местное время пользователя)",
    )


class MedicationRemindersCreate(BaseModel):
    times: list[time] | None = Field(
        default=None,
        max_length=12,
        description="Время напоминаний; если не указано — подбирается по times_per_day / interval_hours",
    )


class PatientMedicationUpdate(BaseModel):
    medication_code: str | None = None
    started_at: date | None = None
    ended_at: date | None = None
    dose_text: str | None = Field(default=None, max_length=64)
    times_per_day: int | None = Field(default=None, ge=0)
    interval_hours: int | None = Field(default=None, ge=0)
    treatment_effect: TreatmentEffect | None = None
    is_active: bool | None = None


class PatientMedicationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    medication_code: str | None = None
    is_active: bool
    started_at: date | None = None
    ended_at: date | None = None
    dose_text: str | None = Field(default=None, max_length=64)
    times_per_day: int | None = None
    interval_hours: int | None = None
    treatment_effect: str | None = None


class MedicationIntakeLogCreate(BaseModel):
    intake_date: datetime | None = None
    dose_taken: int | None = Field(default=None, ge=0)
    effect: TreatmentEffect | None = None
    note: str | None = Field(default=None, max_length=512)


class MedicationIntakeLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    patient_medication_id: int
    logged_at: datetime
    dose_taken: int | None = None
    effect: str | None = None
    note: str | None = None