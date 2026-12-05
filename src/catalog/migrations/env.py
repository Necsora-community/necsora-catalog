"""Alembic environment.

Migrations run automatically at startup (see db.run_migrations) or from the CLI:
    DB_URL=postgresql://... alembic upgrade head
"""

import os

from alembic import context
from sqlalchemy import Connection, text

from catalog import SCHEMA
from catalog.db import make_engine
from catalog.models import Base

config = context.config
target_metadata = Base.metadata


def run(connection: Connection) -> None:
    is_postgres = connection.dialect.name == "postgresql"
    if is_postgres:
        connection.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"'))
        connection = connection.execution_options(schema_translate_map={None: SCHEMA})
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table_schema=SCHEMA if is_postgres else None,
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise SystemExit("Offline migrations are not supported; set DB_URL and run online.")

shared_connection = config.attributes.get("connection")
if shared_connection is not None:
    run(shared_connection)
else:
    engine = make_engine(os.environ["DB_URL"], SCHEMA)
    with engine.begin() as connection:
        run(connection)
