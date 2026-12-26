"""preferences"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "preferences",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("theme", sa.Text(), nullable=False),
        sa.Column("check_in_hours", sa.Integer(), nullable=False),
        sa.Column("decision_policy", sa.Text(), nullable=False),
        sa.Column("requests_per_agent", sa.Integer(), nullable=False),
        sa.Column("tasks_per_agent", sa.Integer(), nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_preferences_one_row")),
        sa.CheckConstraint("theme IN ('system', 'light', 'dark')", name=op.f("ck_preferences_theme")),
        sa.CheckConstraint("decision_policy IN ('owner', 'auto')", name=op.f("ck_preferences_decision_policy")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_preferences")),
    )


def downgrade() -> None:
    op.drop_table("preferences")
