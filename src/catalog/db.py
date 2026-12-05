"""Database engine, sessions and migrations.

Each component owns a dedicated Postgres schema (named after the component), so several
components can safely share one database (e.g. a single Supabase project).
"""

from collections.abc import Iterator
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi import Request
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def normalize_url(url: str) -> str:
    """Accept plain postgres:// URLs (as given by Supabase/Railway) and use the psycopg driver."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url.removeprefix(prefix)
    return url


def make_engine(url: str, schema: str) -> Engine:
    url = normalize_url(url)
    if url.startswith("sqlite"):
        # Used by tests and local development; SQLite has no schemas.
        if url in ("sqlite://", "sqlite:///:memory:"):
            # One shared connection: fine for quick experiments, not for concurrent work.
            return create_engine(
                url, connect_args={"check_same_thread": False}, poolclass=StaticPool
            )
        return create_engine(url, connect_args={"check_same_thread": False})
    engine = create_engine(url, pool_pre_ping=True)
    # Tables are declared without a schema and mapped to the component schema here.
    return engine.execution_options(schema_translate_map={None: schema})


def run_migrations(engine: Engine) -> None:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


def get_session(request: Request) -> Iterator[Session]:
    """FastAPI dependency: one session per request."""
    with request.app.state.session_factory() as session:
        yield session
