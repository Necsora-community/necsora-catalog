from sqlalchemy import inspect, text

from catalog.db import run_migrations


def test_migrations_create_tables(client):
    tables = set(inspect(client.app.state.engine).get_table_names())
    expected = {"components", "versions", "contracts", "operations", "event_links", "deployments"}
    expected |= {"users", "user_tokens"}
    assert expected | {"outbox", "processed_events", "alembic_version"} <= tables


def test_migrations_are_idempotent(client):
    engine = client.app.state.engine
    run_migrations(engine)  # already applied at startup: must be a no-op
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
    assert version == "0004"
