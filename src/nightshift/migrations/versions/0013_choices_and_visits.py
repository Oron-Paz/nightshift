"""choices and visits"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0013"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("decisions", sa.Column("choices", postgresql.JSONB(none_as_null=True), nullable=True))
    op.add_column("decisions", sa.Column("picked", sa.Integer(), nullable=True))
    op.create_table(
        "owner_visit",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("returned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recap_until", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("id = 1", name=op.f("ck_owner_visit_one_row")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_owner_visit")),
    )


def downgrade() -> None:
    op.drop_table("owner_visit")
    op.drop_column("decisions", "picked")
    op.drop_column("decisions", "choices")
