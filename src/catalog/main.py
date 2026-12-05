"""Application entry point.

Run with:  uvicorn <package>.main:build_app --factory
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from necsora_core import create_app
from necsora_core.events import EventBus, broker_from_url
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from . import COMPONENT, DESCRIPTION, MULTI_TENANT, SCHEMA, __version__, handlers
from .api import items
from .db import make_engine, run_migrations
from .models import event_tables
from .settings import Settings

logger = logging.getLogger(__name__)


def build_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    engine = make_engine(settings.db_url, SCHEMA)
    bus = EventBus(
        component=COMPONENT,
        engine=engine,
        tables=event_tables,
        broker=broker_from_url(settings.bus_url),
        multi_tenant=MULTI_TENANT,
    )
    handlers.register(bus)

    def database_ready() -> None:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if settings.migrate_on_start:
            run_migrations(engine)
        if not settings.bus_url:
            logger.warning("BUS_URL is not set: events are delivered in-process only")
        await bus.start()
        try:
            yield
        finally:
            await bus.stop()
            engine.dispose()

    app = create_app(
        name=COMPONENT,
        version=__version__,
        settings=settings,
        description=DESCRIPTION,
        ready_checks={"database": database_ready},
        lifespan=lifespan,
        mcp=True,
    )
    app.state.engine = engine
    app.state.session_factory = sessionmaker(engine, expire_on_commit=False)
    app.state.bus = bus
    app.include_router(items.router, prefix="/v1")
    return app
