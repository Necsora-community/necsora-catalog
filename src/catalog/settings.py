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
    necsora_catalog_clerk_publishable_key: str | None = Field(
        default=None,
        description="Clerk publishable key (pk_...) of the instance that signs people in; "
        "unset disables the account page. OIDC_ISSUER_URL must be the same instance",
    )
    necsora_catalog_public_url: str | None = Field(
        default=None,
        description="Public origin of the catalog (https://catalog.example.com): the only "
        "origin whose Clerk sessions the account API accepts",
    )
    necsora_catalog_admin_emails: str | None = Field(
        default=None,
        description="Comma-separated emails that become active administrators when they sign in",
    )
    necsora_catalog_require_approval: bool = Field(
        default=True, description="New users wait for an administrator to approve them"
    )
    necsora_catalog_signing_key_file: str | None = Field(
        default=None,
        description="PEM file with the EC (P-256) private key the catalog signs component "
        "tokens with; unset disables token issuing",
    )
    necsora_catalog_signing_key_previous_file: str | None = Field(
        default=None,
        description="PEM file with the previous key (only its public part is published), kept "
        "while tokens signed with it are still valid after a rotation",
    )
    necsora_catalog_access_token_seconds: int = Field(
        default=3600, ge=60, le=86400, description="Lifetime of the tokens signed for components"
    )
    necsora_catalog_token_default_days: int = Field(default=90, ge=1)
    necsora_catalog_exchange_retention_days: int = Field(
        default=90, ge=1, description="How long the list of token requests is kept"
    )
    necsora_catalog_token_max_days: int = Field(default=365, ge=1)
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

    @property
    def admin_emails(self) -> frozenset[str]:
        raw = self.necsora_catalog_admin_emails or ""
        return frozenset(e.strip().lower() for e in raw.split(",") if e.strip())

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
