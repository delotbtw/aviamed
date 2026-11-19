"""roles: sports_doctor and director; the sports doctor role replaces doctor_profiles.can_issue_conclusion

Revision ID: c4e6a8b0d2f4
Revises: b7d2f4a6c8e1
Create Date: 2026-12-28 10:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "c4e6a8b0d2f4"
down_revision: Union[str, Sequence[str], None] = "b7d2f4a6c8e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


OLD_ROLES = ("admin", "registrar", "doctor", "athlete", "coach")
NEW_ROLES = ("admin", "registrar", "doctor", "sports_doctor", "director", "athlete", "coach")
# Marks the history rows of slots closed here, so that the downgrade reopens exactly those.
CLOSE_COMMENT = "Слот закрыт: врач переведён в спортивные врачи"
REOPEN_COMMENT = "Слот открыт: отмена перевода в спортивные врачи"


def _set_role_check(roles: tuple[str, ...]) -> None:
    op.drop_constraint(op.f("ck_users_user_role"), "users", type_="check")
    op.create_check_constraint(op.f("ck_users_user_role"), "users", sa.column("role").in_(roles))


def upgrade() -> None:
    """Upgrade schema."""
    _set_role_check(NEW_ROLES)
    op.execute(
        "UPDATE users SET role = 'sports_doctor', updated_at = now() WHERE role = 'doctor' "
        "AND id IN (SELECT user_id FROM doctor_profiles WHERE can_issue_conclusion)"
    )
    # The sports doctor has no slots. Booked ones stay: their athletes already have an appointment.
    op.execute(
        sa.text(
            """
            WITH closed AS (
                UPDATE slots SET status = 'closed', updated_at = now()
                WHERE status = 'free' AND doctor_id IN (SELECT id FROM users WHERE role = 'sports_doctor')
                RETURNING id
            )
            INSERT INTO status_history (entity_type, entity_id, from_status, to_status, comment)
            SELECT 'slot', id, 'free', 'closed', :comment FROM closed
            """
        ).bindparams(comment=CLOSE_COMMENT)
    )
    op.drop_column("doctor_profiles", "can_issue_conclusion")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM users WHERE role = 'director') THEN
                RAISE EXCEPTION 'Cannot downgrade: there are users with the director role. Change their role first.';
            END IF;
        END $$
        """
    )
    op.add_column(
        "doctor_profiles",
        sa.Column("can_issue_conclusion", sa.Boolean(), server_default="false", nullable=False),
    )
    op.execute(
        "UPDATE doctor_profiles SET can_issue_conclusion = true "
        "WHERE user_id IN (SELECT id FROM users WHERE role = 'sports_doctor')"
    )
    op.execute(
        sa.text(
            """
            WITH reopened AS (
                UPDATE slots SET status = 'free', updated_at = now()
                WHERE status = 'closed' AND id IN (
                    SELECT entity_id FROM (
                        SELECT DISTINCT ON (entity_id) entity_id, comment FROM status_history
                        WHERE entity_type = 'slot' ORDER BY entity_id, id DESC
                    ) AS latest
                    WHERE comment = :closed_comment
                )
                RETURNING id
            )
            INSERT INTO status_history (entity_type, entity_id, from_status, to_status, comment)
            SELECT 'slot', id, 'closed', 'free', :comment FROM reopened
            """
        ).bindparams(closed_comment=CLOSE_COMMENT, comment=REOPEN_COMMENT)
    )
    op.execute("UPDATE users SET role = 'doctor', updated_at = now() WHERE role = 'sports_doctor'")
    _set_role_check(OLD_ROLES)
