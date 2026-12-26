"""agents wake agents"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("preferences", sa.Column("agent_wakes_per_day", sa.Integer(), nullable=False, server_default="50"))
    op.alter_column("preferences", "agent_wakes_per_day", server_default=None)
    op.add_column("wakeups", sa.Column("agent_wakes", sa.Integer(), nullable=False, server_default="0"))
    op.alter_column("wakeups", "agent_wakes", server_default=None)
    op.add_column("wakeups", sa.Column("agent_wakes_since", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("wakeups", "agent_wakes_since")
    op.drop_column("wakeups", "agent_wakes")
    op.drop_column("preferences", "agent_wakes_per_day")
