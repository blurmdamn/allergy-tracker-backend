"""medication reminders, user timezone, reminder snooze

Revision ID: c5e8a2d4f6b1
Revises: 79f0aa0c83e7
Create Date: 2026-11-29 15:00:00

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c5e8a2d4f6b1"
down_revision: Union[str, Sequence[str], None] = "79f0aa0c83e7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


OLD_TYPES = "'daily_checkin', 'asit_visit', 'questionnaire', 'custom'"
NEW_TYPES = "'daily_checkin', 'medication', 'asit_visit', 'questionnaire', 'custom'"


def upgrade() -> None:
    # --- users ---
    op.add_column(
        "users",
        sa.Column(
            "timezone",
            sa.String(length=64),
            nullable=False,
            server_default="Asia/Almaty",
        ),
    )
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.create_check_constraint("ck_users_role", "users", "role IN ('patient', 'admin')")

    # --- reminders ---
    op.add_column(
        "reminders",
        sa.Column("patient_medication_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_reminders_patient_medication_id",
        "reminders",
        "patient_medications",
        ["patient_medication_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_reminders_patient_medication_id",
        "reminders",
        ["patient_medication_id"],
    )
    op.add_column("reminders", sa.Column("snoozed_until", sa.DateTime(), nullable=True))

    op.drop_constraint("ck_reminders_type", "reminders", type_="check")
    op.create_check_constraint("ck_reminders_type", "reminders", f"type IN ({NEW_TYPES})")
    op.create_check_constraint(
        "ck_reminders_medication_course",
        "reminders",
        "type <> 'medication' OR patient_medication_id IS NOT NULL",
    )

    # message в модели обязателен; в БД колонка была nullable
    op.execute("UPDATE reminders SET message = '' WHERE message IS NULL")
    op.alter_column("reminders", "message", existing_type=sa.String(length=512), nullable=False)


def downgrade() -> None:
    op.alter_column("reminders", "message", existing_type=sa.String(length=512), nullable=True)

    op.execute("DELETE FROM reminders WHERE type = 'medication'")
    op.drop_constraint("ck_reminders_medication_course", "reminders", type_="check")
    op.drop_constraint("ck_reminders_type", "reminders", type_="check")
    op.create_check_constraint("ck_reminders_type", "reminders", f"type IN ({OLD_TYPES})")

    op.drop_column("reminders", "snoozed_until")
    op.drop_index("ix_reminders_patient_medication_id", table_name="reminders")
    op.drop_constraint("fk_reminders_patient_medication_id", "reminders", type_="foreignkey")
    op.drop_column("reminders", "patient_medication_id")

    op.execute("UPDATE users SET role = 'patient' WHERE role <> 'patient'")
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.create_check_constraint("ck_users_role", "users", "role IN ('patient')")
    op.drop_column("users", "timezone")
