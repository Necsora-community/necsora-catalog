from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from catalog.db import MIGRATIONS_DIR, run_migrations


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
    assert version == "0005"


def test_existing_users_get_a_customer_tenant(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0004")
        for n in (1, 2):
            connection.execute(
                text(
                    "INSERT INTO users (id, clerk_user_id, email, role, status, created_at) "
                    "VALUES (:i, :c, :e, 'user', 'active', '2026-12-01')"
                ),
                {"i": f"id{n}", "c": f"user_{n}", "e": f"u{n}@example.test"},
            )
        connection.execute(
            text(
                "INSERT INTO user_tokens (id, user_id, name, prefix, token_hash, created_at, "
                "expires_at) VALUES "
                "('t1', 'id1', 'bot', 'ncat_abcd', 'h', '2026-12-01', '2027-01-01')"
            )
        )
    run_migrations(engine)
    with engine.connect() as connection:
        ids = [r[0] for r in connection.execute(text("SELECT customer_id FROM users"))]
        access = connection.execute(text("SELECT access FROM user_tokens")).scalar()
    assert len(set(ids)) == 2 and all(i.startswith("c_") and len(i) == 22 for i in ids)
    assert access == "read"  # existing tokens keep reading only
