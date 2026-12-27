"""guides and memory"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "notes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("goal_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind = 'guide' OR goal_id IS NOT NULL", name=op.f("ck_notes_memory_has_goal")),
        sa.CheckConstraint("kind IN ('guide', 'memory')", name=op.f("ck_notes_kind")),
        sa.ForeignKeyConstraint(["goal_id"], ["goals.id"], name=op.f("fk_notes_goal_id_goals")),
        sa.ForeignKeyConstraint(["updated_by"], ["agents.id"], name=op.f("fk_notes_updated_by_agents")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notes")),
    )
    op.create_index(op.f("ix_notes_goal_id"), "notes", ["goal_id"], unique=False)
    op.create_table(
        "note_revisions",
        sa.Column("note_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("saved_by", sa.Uuid(), nullable=True),
        sa.Column("saved_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["note_id"], ["notes.id"], name=op.f("fk_note_revisions_note_id_notes")),
        sa.ForeignKeyConstraint(["saved_by"], ["agents.id"], name=op.f("fk_note_revisions_saved_by_agents")),
        sa.PrimaryKeyConstraint("note_id", "version", name=op.f("pk_note_revisions")),
    )


def downgrade() -> None:
    op.drop_table("note_revisions")
    op.drop_index(op.f("ix_notes_goal_id"), table_name="notes")
    op.drop_table("notes")
