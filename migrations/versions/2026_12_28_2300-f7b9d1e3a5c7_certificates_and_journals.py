"""health certificates, registration journals, record counter; final shape of conclusions

Revision ID: f7b9d1e3a5c7
Revises: e6a8c0d2f4b6
Create Date: 2026-12-28 23:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "f7b9d1e3a5c7"
down_revision: Union[str, Sequence[str], None] = "e6a8c0d2f4b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _timestamp(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False)


def _fk(table: str, column: str, target: str, referred: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [target], name=op.f(f"fk_{table}_{column}_{referred}"), ondelete="RESTRICT"
    )


def _journal(table: str, number_target: str, referred: str) -> None:
    op.create_table(
        table,
        sa.Column("number", sa.String(64), nullable=False),
        sa.Column("exam_date", sa.Date(), nullable=False),
        sa.Column("full_name", sa.String(320), nullable=False),
        sa.Column("doctor_name", sa.String(320), nullable=False),
        sa.Column("category", sa.String(32), nullable=False),
        sa.Column("birth_date", sa.Text(), nullable=False),
        sa.Column("health_group", sa.Text(), nullable=True),
        sa.Column("physical_group", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("id", sa.Integer(), nullable=False),
        _timestamp("created_at"),
        sa.CheckConstraint("category IN ('sport', 'paid', 'dms')", name=op.f(f"ck_{table}_journal_category")),
        _fk(table, "number", number_target, referred),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.UniqueConstraint("number", name=op.f(f"uq_{table}_number")),
    )
    op.create_index(op.f(f"ix_{table}_exam_date"), table, ["exam_date"])


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM conclusions WHERE decision = 'reexamination') THEN
                RAISE EXCEPTION 'Cannot upgrade: there are conclusions with the reexamination decision.';
            END IF;
        END $$
        """
    )

    op.create_table(
        "record_counters",
        sa.Column("year", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("last_value", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("year", name=op.f("pk_record_counters")),
    )
    op.create_table(
        "health_certificates",
        sa.Column("case_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("number", sa.String(64), nullable=True),
        sa.Column("health_group", sa.Text(), nullable=True),
        sa.Column("physical_group", sa.Text(), nullable=True),
        sa.Column("return_comment", sa.Text(), nullable=True),
        sa.Column("approved_by", sa.Integer(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Integer(), nullable=False),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "status IN ('awaiting', 'approved', 'returned')",
            name=op.f("ck_health_certificates_certificate_status"),
        ),
        sa.CheckConstraint(
            "(status = 'approved') = (number IS NOT NULL) AND (status = 'approved') = (approved_at IS NOT NULL)",
            name=op.f("ck_health_certificates_approval"),
        ),
        _fk("health_certificates", "case_id", "medical_cases.id", "medical_cases"),
        _fk("health_certificates", "approved_by", "users.id", "users"),
        _fk("health_certificates", "created_by", "users.id", "users"),
        _fk("health_certificates", "updated_by", "users.id", "users"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_health_certificates")),
        sa.UniqueConstraint("case_id", name=op.f("uq_health_certificates_case_id")),
        sa.UniqueConstraint("number", name=op.f("uq_health_certificates_number")),
    )
    op.create_index(op.f("ix_health_certificates_status"), "health_certificates", ["status"])
    # Cases that already wait for the director: their health groups are read when the certificate is approved.
    op.execute(
        "INSERT INTO health_certificates (case_id, status) "
        "SELECT id, 'awaiting' FROM medical_cases WHERE status = 'awaiting_approval'"
    )
    _journal("certificate_journal", "health_certificates.number", "health_certificates")
    _journal("admission_journal", "certificate_journal.number", "certificate_journal")

    name = op.f("ck_conclusions_decision")
    op.drop_constraint(name, "conclusions", type_="check")
    op.execute(
        "UPDATE conclusions SET decision = 'admitted_restricted' WHERE decision = 'admitted' AND has_restrictions"
    )
    op.create_check_constraint(name, "conclusions", "decision IN ('admitted', 'admitted_restricted', 'not_admitted')")
    op.drop_column("conclusions", "has_restrictions")
    op.alter_column("conclusions", "valid_until", existing_type=sa.Date(), nullable=True)
    op.execute("UPDATE conclusions SET valid_until = NULL WHERE decision = 'not_admitted'")
    op.create_check_constraint(
        op.f("ck_conclusions_term"), "conclusions", "(valid_until IS NULL) = (decision = 'not_admitted')"
    )
    op.create_check_constraint(
        op.f("ck_conclusions_restrictions_text"),
        "conclusions",
        "decision <> 'admitted_restricted' OR restrictions IS NOT NULL",
    )
    op.create_foreign_key(
        op.f("fk_conclusions_number_health_certificates"),
        "conclusions",
        "health_certificates",
        ["number"],
        ["number"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    """Downgrade schema. Certificates and both journals are lost."""
    op.drop_constraint(op.f("fk_conclusions_number_health_certificates"), "conclusions", type_="foreignkey")
    op.drop_constraint(op.f("ck_conclusions_restrictions_text"), "conclusions", type_="check")
    op.drop_constraint(op.f("ck_conclusions_term"), "conclusions", type_="check")
    op.execute("UPDATE conclusions SET valid_until = issued_at::date WHERE valid_until IS NULL")
    op.alter_column("conclusions", "valid_until", existing_type=sa.Date(), nullable=False)
    op.add_column("conclusions", sa.Column("has_restrictions", sa.Boolean(), server_default="false", nullable=False))
    name = op.f("ck_conclusions_decision")
    op.drop_constraint(name, "conclusions", type_="check")
    op.execute(
        "UPDATE conclusions SET decision = 'admitted', has_restrictions = true WHERE decision = 'admitted_restricted'"
    )
    op.create_check_constraint(name, "conclusions", "decision IN ('admitted', 'not_admitted', 'reexamination')")
    op.alter_column("conclusions", "has_restrictions", server_default=None)

    op.drop_table("admission_journal")
    op.drop_table("certificate_journal")
    op.drop_table("health_certificates")
    op.drop_table("record_counters")
