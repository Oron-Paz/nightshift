"""agents write guides"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("preferences", sa.Column("agents_write_guides", sa.Boolean(), nullable=False, server_default="false"))
    op.alter_column("preferences", "agents_write_guides", server_default=None)


def downgrade() -> None:
    op.drop_column("preferences", "agents_write_guides")
