"""Customer tenant of each user and access level of each token

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-20
"""

import secrets

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("customer_id", sa.String(64), nullable=True))
    connection = op.get_bind()
    for (user_id,) in connection.execute(sa.text("SELECT id FROM users")).all():
        connection.execute(
            sa.text("UPDATE users SET customer_id = :c WHERE id = :i"),
            {"c": "c_" + secrets.token_hex(10), "i": user_id},
        )
    with op.batch_alter_table("users") as batch:
        batch.alter_column("customer_id", existing_type=sa.String(64), nullable=False)
        batch.create_unique_constraint("uq_users_customer_id", ["customer_id"])
    with op.batch_alter_table("user_tokens") as batch:
        batch.add_column(sa.Column("access", sa.String(10), nullable=False, server_default="read"))


def downgrade() -> None:
    with op.batch_alter_table("user_tokens") as batch:
        batch.drop_column("access")
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("uq_users_customer_id", type_="unique")
        batch.drop_column("customer_id")
