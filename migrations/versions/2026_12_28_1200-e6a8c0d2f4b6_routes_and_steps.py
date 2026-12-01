"""examination route template, repeated attempts, appointments bound to a route step

Revision ID: e6a8c0d2f4b6
Revises: d5f7b9c1e3a5
Create Date: 2026-12-28 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "e6a8c0d2f4b6"
down_revision: Union[str, Sequence[str], None] = "d5f7b9c1e3a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# (table, column, constraint name, old values, added value)
CHECKS = (
    ("exam_programs", "code", "program_code", ("base", "umo"), "short"),
    ("examinations", "status", "exam_status", ("pending", "done"), "additional"),
    (
        "medical_cases",
        "status",
        "case_status",
        ("registered", "in_progress", "awaiting_conclusion", "completed", "cancelled", "expired"),
        "awaiting_approval",
    ),
)


def _replace_checks(*, extended: bool) -> None:
    for table, column, name, values, added in CHECKS:
        full_name = op.f(f"ck_{table}_{name}")
        op.drop_constraint(full_name, table, type_="check")
        op.create_check_constraint(full_name, table, sa.column(column).in_((*values, added) if extended else values))


def upgrade() -> None:
    """Upgrade schema."""
    _replace_checks(extended=True)

    op.add_column(
        "exam_types",
        sa.Column("result_template", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
    )
    op.add_column("exam_program_items", sa.Column("position", sa.SmallInteger(), server_default="0", nullable=False))

    op.add_column("examinations", sa.Column("is_required", sa.Boolean(), server_default="true", nullable=False))
    op.add_column("examinations", sa.Column("position", sa.SmallInteger(), server_default="0", nullable=False))
    op.add_column("examinations", sa.Column("attempt", sa.SmallInteger(), server_default="1", nullable=False))
    op.add_column("examinations", sa.Column("is_current", sa.Boolean(), server_default="true", nullable=False))
    op.add_column("examinations", sa.Column("indicators", sa.Text(), nullable=True))
    op.add_column("examinations", sa.Column("lab_code", sa.Text(), nullable=True))
    # Repeated rows of one step (left by a downgrade) become its attempts, the last one current.
    op.execute(
        """
        UPDATE examinations e SET attempt = n.attempt, is_current = n.attempt = n.total
        FROM (
            SELECT id,
                   row_number() OVER (PARTITION BY case_id, exam_type_id ORDER BY id) AS attempt,
                   count(*) OVER (PARTITION BY case_id, exam_type_id) AS total
            FROM examinations
        ) n
        WHERE e.id = n.id
        """
    )
    op.create_index(
        "uq_examinations_current",
        "examinations",
        ["case_id", "exam_type_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )

    op.add_column("appointments", sa.Column("exam_type_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        op.f("fk_appointments_exam_type_id_exam_types"),
        "appointments",
        "exam_types",
        ["exam_type_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "uq_appointments_step_active",
        "appointments",
        ["case_id", "exam_type_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('booked', 'arrived')"),
    )


def downgrade() -> None:
    """Downgrade schema. Route fields, indicators and lab codes are lost."""
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM medical_cases c JOIN exam_programs p ON p.id = c.program_id WHERE p.code = 'short'
            ) THEN
                RAISE EXCEPTION 'Cannot downgrade: there are cases of the short program. Remove them first.';
            END IF;
        END $$
        """
    )
    op.execute("DELETE FROM exam_programs WHERE code = 'short'")  # its items cascade
    op.execute("UPDATE examinations SET status = 'pending' WHERE status = 'additional'")
    op.execute("UPDATE medical_cases SET status = 'in_progress' WHERE status = 'awaiting_approval'")
    _replace_checks(extended=False)

    op.drop_index("uq_appointments_step_active", table_name="appointments")
    op.drop_constraint(op.f("fk_appointments_exam_type_id_exam_types"), "appointments", type_="foreignkey")
    op.drop_column("appointments", "exam_type_id")

    op.drop_index("uq_examinations_current", table_name="examinations")
    for column in ("lab_code", "indicators", "is_current", "attempt", "position", "is_required"):
        op.drop_column("examinations", column)

    op.drop_column("exam_program_items", "position")
    op.drop_column("exam_types", "result_template")
