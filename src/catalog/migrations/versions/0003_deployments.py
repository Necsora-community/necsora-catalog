"""Create deployments table

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-18
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "deployments",
        sa.Column("id", sa.String(26), primary_key=True),
        sa.Column(
            "component_name",
            sa.String(64),
            sa.ForeignKey("components.name", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("environment", sa.String(20), nullable=False),
        sa.Column("version", sa.String(64), nullable=False),
        sa.Column("url", sa.String(300), nullable=True),
        sa.Column("reported_by", sa.String(200), nullable=False),
        sa.Column("reported_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("component_name", "environment", name="uq_deployments_component_env"),
    )
    op.create_index("ix_deployments_component_name", "deployments", ["component_name"])


def downgrade() -> None:
    op.drop_index("ix_deployments_component_name", table_name="deployments")
    op.drop_table("deployments")
