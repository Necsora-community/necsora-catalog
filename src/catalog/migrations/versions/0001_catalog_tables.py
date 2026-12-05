"""Create catalog tables

Revision ID: 0001
Revises:
Create Date: 2026-12-05
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "components",
        sa.Column("name", sa.String(64), primary_key=True),
        sa.Column("repository", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("maturity", sa.String(20), nullable=True),
        sa.Column("agent_summary", sa.Text(), nullable=True),
        sa.Column("latest_version", sa.String(64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "versions",
        sa.Column("id", sa.String(26), primary_key=True),
        sa.Column(
            "component_name",
            sa.String(64),
            sa.ForeignKey("components.name", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.String(64), nullable=False),
        sa.Column("tag", sa.String(100), nullable=False),
        sa.Column("commit", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("errors", sa.JSON(), nullable=False),
        sa.Column("manifest", sa.JSON(), nullable=True),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("component_name", "version", name="uq_versions_component"),
    )
    for table, extra in (
        (
            "contracts",
            [
                sa.Column("kind", sa.String(20), nullable=False),
                sa.Column("event_type", sa.String(200), nullable=True),
                sa.Column("path", sa.String(300), nullable=False),
                sa.Column("content", sa.Text(), nullable=False),
                sa.Column("sha256", sa.String(64), nullable=False),
            ],
        ),
        (
            "operations",
            [
                sa.Column("operation_id", sa.String(200), nullable=False),
                sa.Column("method", sa.String(10), nullable=False),
                sa.Column("path", sa.String(300), nullable=False),
                sa.Column("summary", sa.Text(), nullable=True),
            ],
        ),
        (
            "event_links",
            [
                sa.Column("event_type", sa.String(200), nullable=False),
                sa.Column("role", sa.String(10), nullable=False),
                sa.Column("required", sa.Boolean(), nullable=False),
            ],
        ),
    ):
        op.create_table(
            table,
            sa.Column("id", sa.String(26), primary_key=True),
            sa.Column(
                "version_id",
                sa.String(26),
                sa.ForeignKey("versions.id", ondelete="CASCADE"),
                nullable=False,
            ),
            *extra,
        )
        op.create_index(f"ix_{table}_version_id", table, ["version_id"])
    op.create_index("ix_event_links_type_role", "event_links", ["event_type", "role"])


def downgrade() -> None:
    for table in ("event_links", "operations", "contracts"):
        op.drop_table(table)
    op.drop_table("versions")
    op.drop_table("components")
