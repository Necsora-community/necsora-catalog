from necsora_core import ComponentSettings
from pydantic import Field


class Settings(ComponentSettings):
    """Configuration read from environment variables.

    Standard variables (PORT, LOG_LEVEL, AUTH_MODE, OIDC_*, OTEL_*) come from
    ComponentSettings. Component-specific variables start with CATALOG_.
    """

    db_url: str = Field(description="Database URL (DB_URL), e.g. postgresql://user:pass@host/db")
    bus_url: str | None = Field(
        default=None,
        description="Event broker URL (BUS_URL), e.g. nats://localhost:4222; "
        "unset = in-process only (development)",
    )
    catalog_migrate_on_start: bool = Field(
        default=True, description="Apply database migrations at startup"
    )

    @property
    def migrate_on_start(self) -> bool:
        return self.catalog_migrate_on_start
