from typing import Literal

from necsora_core import ComponentSettings, ConfigurationError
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
    necsora_catalog_migrate_on_start: bool = Field(
        default=True, description="Apply database migrations at startup"
    )
    necsora_catalog_source: Literal["github", "local"] = Field(
        default="github", description="Where releases are read from"
    )
    necsora_catalog_github_org: str | None = Field(
        default=None, description="GitHub organization to index"
    )
    necsora_catalog_github_token: str | None = Field(
        default=None, description="Read-only GitHub token"
    )
    necsora_catalog_github_api_url: str = Field(default="https://api.github.com")
    necsora_catalog_local_path: str | None = Field(
        default=None, description="Folder of releases: <repository>/<tag>/<files>"
    )
    necsora_catalog_webhook_secret: str | None = Field(
        default=None, description="Secret of the GitHub webhook; unset disables the webhook"
    )
    necsora_catalog_sync_interval: int = Field(
        default=86400, ge=0, description="Seconds between full syncs; 0 disables periodic sync"
    )
    necsora_catalog_report_key_sha256: str | None = Field(
        default=None,
        description="SHA-256 (hex) of the key deploy pipelines use to report deployments, "
        "comma-separated to rotate keys; unset disables key authentication",
    )
    necsora_catalog_sync_on_start: bool = Field(
        default=True, description="Run a full sync at startup"
    )

    @property
    def migrate_on_start(self) -> bool:
        return self.necsora_catalog_migrate_on_start

    @property
    def report_key_hashes(self) -> tuple[str, ...]:
        raw = self.necsora_catalog_report_key_sha256 or ""
        return tuple(h.strip().lower() for h in raw.split(",") if h.strip())

    def check_report_keys(self) -> None:
        for digest in self.report_key_hashes:
            if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ConfigurationError(
                    "NECSORA_CATALOG_REPORT_KEY_SHA256 must hold SHA-256 hashes: 64 hexadecimal "
                    "characters each, separated by commas (hash the key, not the key itself)"
                )

    def check_source(self) -> None:
        if self.necsora_catalog_source == "github" and not self.necsora_catalog_github_org:
            raise ConfigurationError(
                "NECSORA_CATALOG_SOURCE=github requires NECSORA_CATALOG_GITHUB_ORG"
            )
        if self.necsora_catalog_source == "local" and not self.necsora_catalog_local_path:
            raise ConfigurationError(
                "NECSORA_CATALOG_SOURCE=local requires NECSORA_CATALOG_LOCAL_PATH"
            )
