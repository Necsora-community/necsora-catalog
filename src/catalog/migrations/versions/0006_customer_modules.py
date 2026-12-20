"""Components each customer has chosen to use, and a listing flag on components

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-20
"""

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op
from necsora_core import new_ulid

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("components") as batch:
        batch.add_column(
            sa.Column("listed", sa.Boolean(), nullable=False, server_default=sa.true())
        )
    op.create_table(
        "customer_modules",
        sa.Column("id", sa.String(26), primary_key=True),
        sa.Column("customer_id", sa.String(64), nullable=False),
        sa.Column(
            "component_name",
            sa.String(64),
            sa.ForeignKey("components.name", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("access", sa.String(10), nullable=False),
        sa.Column("enabled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("customer_id", "component_name", name="uq_customer_modules"),
    )
    op.create_index("ix_customer_modules_customer_id", "customer_modules", ["customer_id"])
    op.create_index("ix_customer_modules_component_name", "customer_modules", ["component_name"])
    # Before this release every customer could ask for a token for any component. Keep what they
    # could use: enable, with full access, the components that are deployed somewhere.
    connection = op.get_bind()
    customers = [r[0] for r in connection.execute(sa.text("SELECT customer_id FROM users"))]
    deployed = [
        r[0] for r in connection.execute(sa.text("SELECT DISTINCT component_name FROM deployments"))
    ]
    moment = datetime.now(UTC)
    table = sa.table(
        "customer_modules",
        sa.column("id"),
        sa.column("customer_id"),
        sa.column("component_name"),
        sa.column("access"),
        sa.column("enabled_at"),
        sa.column("updated_at"),
    )
    rows = [
        {
            "id": new_ulid(),
            "customer_id": customer,
            "component_name": name,
            "access": "admin",
            "enabled_at": moment,
            "updated_at": moment,
        }
        for customer in customers
        for name in deployed
    ]
    if rows:
        op.bulk_insert(table, rows)


def downgrade() -> None:
    op.drop_index("ix_customer_modules_component_name", table_name="customer_modules")
    op.drop_index("ix_customer_modules_customer_id", table_name="customer_modules")
    op.drop_table("customer_modules")
    with op.batch_alter_table("components") as batch:
        batch.drop_column("listed")
