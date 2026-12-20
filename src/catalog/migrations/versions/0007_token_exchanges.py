"""The list of requests for component tokens

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-20
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "token_exchanges",
        sa.Column("id", sa.String(26), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("customer_id", sa.String(64), nullable=False),
        sa.Column("user_id", sa.String(26), nullable=False),
        sa.Column("token_id", sa.String(26), nullable=False),
        sa.Column("audience", sa.String(200), nullable=False),
        sa.Column("requested_scope", sa.String(400), nullable=True),
        sa.Column("granted_scope", sa.String(400), nullable=True),
        sa.Column("outcome", sa.String(30), nullable=False),
        sa.Column("detail", sa.String(300), nullable=True),
        sa.Column("jti", sa.String(26), nullable=True),
    )
    op.create_index("ix_token_exchanges_at", "token_exchanges", ["at"])
    op.create_index("ix_token_exchanges_customer_id_id", "token_exchanges", ["customer_id", "id"])


def downgrade() -> None:
    op.drop_table("token_exchanges")
