"""athlete card, coach roster and online consent; personal and medical columns become encrypted

Revision ID: d5f7b9c1e3a5
Revises: c4e6a8b0d2f4
Create Date: 2026-12-28 11:00:00.000000

"""

from collections.abc import Iterator
from typing import NamedTuple, Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.core.crypto import decrypt, encrypt, identity_fingerprint
from app.models.enums import ExamResult
from app.models.types import Codec, date_codec, decimal_codec, enum_codec, int_codec, str_codec


# revision identifiers, used by Alembic.
revision: str = "d5f7b9c1e3a5"
down_revision: Union[str, Sequence[str], None] = "c4e6a8b0d2f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


BATCH_SIZE = 500


class Field(NamedTuple):
    name: str
    plain_type: sa.types.TypeEngine
    codec: Codec
    nullable: bool = True


# table -> (primary key, columns). The AAD label of a value is "table.column", as in the models.
ENCRYPTED: dict[str, tuple[str, tuple[Field, ...]]] = {
    "users": ("id", (Field("phone", sa.String(32), str_codec),)),
    "athlete_profiles": (
        "user_id",
        (
            Field("birth_date", sa.Date(), date_codec, nullable=False),
            Field("health_group", sa.Integer(), int_codec),
        ),
    ),
    "examinations": (
        "id",
        (
            Field("result", sa.String(32), enum_codec(ExamResult)),
            Field("findings", sa.Text(), str_codec),
        ),
    ),
    "stress_tests": (
        "id",
        (
            Field("hr_rest", sa.SmallInteger(), int_codec),
            Field("hr_peak", sa.SmallInteger(), int_codec),
            Field("hr_rec_1m", sa.SmallInteger(), int_codec),
            Field("hr_rec_3m", sa.SmallInteger(), int_codec),
            Field("bp_before", sa.String(16), str_codec),
            Field("bp_after", sa.String(16), str_codec),
            Field("spo2_min", sa.SmallInteger(), int_codec),
            Field("power_w", sa.SmallInteger(), int_codec),
            Field("duration_s", sa.Integer(), int_codec),
            Field("pwc170", sa.Numeric(7, 2), decimal_codec),
            Field("borg_score", sa.SmallInteger(), int_codec),
            Field("ecg_note", sa.Text(), str_codec),
            Field("vo2max", sa.Numeric(5, 1), decimal_codec),
        ),
    ),
    "conclusions": (
        "id",
        (
            Field("restrictions_term", sa.String(128), str_codec),
            Field("restrictions", sa.Text(), str_codec),
        ),
    ),
}


def _batches(statement: sa.Select, key: sa.ColumnClause) -> Iterator[Sequence[sa.RowMapping]]:
    """Keyset pagination: the whole table is never held in memory."""
    last = 0
    while rows := op.get_bind().execute(statement.where(key > last).order_by(key).limit(BATCH_SIZE)).mappings().all():
        yield rows
        last = rows[-1][key.name]


def _convert(table_name: str, *, encrypting: bool) -> None:
    """Replace every listed column with its encrypted (or decrypted) copy."""
    pk, fields = ENCRYPTED[table_name]
    suffix = "_enc" if encrypting else "_dec"
    for field in fields:
        target_type = sa.Text() if encrypting else field.plain_type
        op.add_column(table_name, sa.Column(field.name + suffix, target_type, nullable=True))

    table = sa.table(
        table_name,
        sa.column(pk, sa.Integer()),
        *(sa.column(f.name, f.plain_type if encrypting else sa.Text()) for f in fields),
        *(sa.column(f.name + suffix, sa.Text() if encrypting else f.plain_type) for f in fields),
    )
    update = (
        table.update()
        .where(table.c[pk] == sa.bindparam("row_key"))
        .values({f.name + suffix: sa.bindparam("new_" + f.name) for f in fields})
    )

    def convert(field: Field, value: object) -> object:
        if value is None:
            return None
        label = f"{table_name}.{field.name}"
        if encrypting:
            return encrypt(field.codec.encode(value), label)
        return field.codec.decode(decrypt(value, label))

    select = sa.select(table.c[pk], *(table.c[f.name] for f in fields))
    for rows in _batches(select, table.c[pk]):
        op.get_bind().execute(
            update,
            [{"row_key": row[pk], **{"new_" + f.name: convert(f, row[f.name]) for f in fields}} for row in rows],
        )

    for field in fields:
        if not field.nullable:
            op.alter_column(table_name, field.name + suffix, nullable=False)
        op.drop_column(table_name, field.name)
        op.alter_column(table_name, field.name + suffix, new_column_name=field.name)


def _fill_identity_hashes() -> None:
    users = sa.table(
        "users",
        sa.column("id", sa.Integer()),
        sa.column("last_name", sa.String()),
        sa.column("first_name", sa.String()),
        sa.column("middle_name", sa.String()),
    )
    profiles = sa.table(
        "athlete_profiles",
        sa.column("user_id", sa.Integer()),
        sa.column("birth_date", sa.Date()),
        sa.column("identity_hash", sa.CHAR(64)),
    )
    select = sa.select(
        profiles.c.user_id, users.c.last_name, users.c.first_name, users.c.middle_name, profiles.c.birth_date
    ).join_from(profiles, users, users.c.id == profiles.c.user_id)
    update = (
        profiles.update()
        .where(profiles.c.user_id == sa.bindparam("row_key"))
        .values(identity_hash=sa.bindparam("fingerprint"))
    )
    for rows in _batches(select, profiles.c.user_id):
        op.get_bind().execute(
            update,
            [
                {
                    "row_key": row["user_id"],
                    "fingerprint": identity_fingerprint(
                        row["last_name"], row["first_name"], row["middle_name"], row["birth_date"]
                    ),
                }
                for row in rows
            ],
        )


def _create_athlete_card() -> None:
    op.add_column("athlete_profiles", sa.Column("course", sa.SmallInteger(), nullable=True))
    op.add_column("athlete_profiles", sa.Column("branch", sa.String(length=128), nullable=True))
    op.add_column("athlete_profiles", sa.Column("lab_code", sa.Text(), nullable=True))
    op.add_column("athlete_profiles", sa.Column("lab_code_hash", sa.CHAR(length=64), nullable=True))
    op.add_column("athlete_profiles", sa.Column("identity_hash", sa.CHAR(length=64), nullable=True))
    # The server default approves the athletes who already exist.
    op.add_column(
        "athlete_profiles",
        sa.Column("approval_status", sa.String(length=32), server_default="approved", nullable=False),
    )
    op.add_column("athlete_profiles", sa.Column("approved_by", sa.Integer(), nullable=True))
    op.add_column("athlete_profiles", sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("athlete_profiles", sa.Column("mai_subject", sa.String(length=64), nullable=True))
    op.create_check_constraint(op.f("ck_athlete_profiles_course_range"), "athlete_profiles", "course BETWEEN 1 AND 6")
    op.create_check_constraint(
        op.f("ck_athlete_profiles_approval_status"),
        "athlete_profiles",
        sa.column("approval_status").in_(("pending", "approved")),
    )
    op.create_foreign_key(
        op.f("fk_athlete_profiles_approved_by_users"),
        "athlete_profiles",
        "users",
        ["approved_by"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(op.f("uq_athlete_profiles_mai_subject"), "athlete_profiles", ["mai_subject"])
    op.create_index(op.f("ix_athlete_profiles_identity_hash"), "athlete_profiles", ["identity_hash"])
    op.create_index(op.f("ix_athlete_profiles_lab_code_hash"), "athlete_profiles", ["lab_code_hash"])


def _create_coach_roster() -> None:
    op.create_table(
        "coach_roster",
        sa.Column("coach_id", sa.Integer(), nullable=False),
        sa.Column("last_name", sa.String(length=100), nullable=False),
        sa.Column("first_name", sa.String(length=100), nullable=False),
        sa.Column("middle_name", sa.String(length=100), nullable=True),
        sa.Column("birth_date", sa.Text(), nullable=False),
        sa.Column("identity_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("study_group", sa.String(length=64), nullable=True),
        sa.Column("athlete_id", sa.Integer(), nullable=True),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        *(
            sa.ForeignKeyConstraint(
                [column], ["users.id"], name=op.f(f"fk_coach_roster_{column}_users"), ondelete="RESTRICT"
            )
            for column in ("coach_id", "athlete_id", "created_by", "updated_by")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_coach_roster")),
        sa.UniqueConstraint("coach_id", "identity_hash", name=op.f("uq_coach_roster_coach_id_identity_hash")),
        sa.UniqueConstraint("athlete_id", name=op.f("uq_coach_roster_athlete_id")),
    )
    op.create_index(op.f("ix_coach_roster_identity_hash"), "coach_roster", ["identity_hash"])


def _extend_consents() -> None:
    op.alter_column("consents", "paper_number", existing_type=sa.String(length=64), nullable=True)
    op.alter_column("consents", "signed_at", existing_type=sa.Date(), nullable=True)
    op.add_column("consents", sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("consents", sa.Column("text_version", sa.String(length=32), nullable=True))
    op.add_column("consents", sa.Column("representative_name", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_consents_paper_number_with_signed_at"),
        "consents",
        "(paper_number IS NULL) = (signed_at IS NULL)",
    )


def upgrade() -> None:
    """Upgrade schema."""
    _create_athlete_card()
    _fill_identity_hashes()  # reads birth_date before it is encrypted
    _create_coach_roster()
    _extend_consents()
    op.drop_constraint(op.f("ck_examinations_exam_result"), "examinations", type_="check")
    for table_name in ENCRYPTED:
        _convert(table_name, encrypting=True)


def downgrade() -> None:
    """Downgrade schema. The athlete card fields, coach lists and online acceptances are lost."""
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM consents WHERE paper_number IS NULL) THEN
                RAISE EXCEPTION 'Cannot downgrade: there are consents without a paper number. Enter it first.';
            END IF;
        END $$
        """
    )
    for table_name in ENCRYPTED:
        _convert(table_name, encrypting=False)
    op.create_check_constraint(
        op.f("ck_examinations_exam_result"),
        "examinations",
        sa.column("result").in_([result.value for result in ExamResult]),
    )

    op.drop_constraint(op.f("ck_consents_paper_number_with_signed_at"), "consents", type_="check")
    op.drop_column("consents", "representative_name")
    op.drop_column("consents", "text_version")
    op.drop_column("consents", "accepted_at")
    op.alter_column("consents", "signed_at", existing_type=sa.Date(), nullable=False)
    op.alter_column("consents", "paper_number", existing_type=sa.String(length=64), nullable=False)

    op.drop_table("coach_roster")

    # Dropping a column also drops its constraints and indexes.
    for column in (
        "mai_subject",
        "approved_at",
        "approved_by",
        "approval_status",
        "identity_hash",
        "lab_code_hash",
        "lab_code",
        "branch",
        "course",
    ):
        op.drop_column("athlete_profiles", column)
