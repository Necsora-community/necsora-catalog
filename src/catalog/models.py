from datetime import UTC, datetime
from typing import Any

from necsora_core.events import EventTables
from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import true as sa_true
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


class UTCDateTime(TypeDecorator[datetime]):
    """Timezone-aware datetime stored in UTC, returned as UTC on every database."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Naive datetimes are not allowed; use datetime.now(UTC)")
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class Base(DeclarativeBase):
    pass


# Outbox and processed-events tables, in the component schema (see migration 0002).
event_tables = EventTables(Base.metadata)

VALID, REJECTED = "valid", "rejected"


class Component(Base):
    """One per repository that publishes a component.yaml."""

    __tablename__ = "components"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    repository: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    maturity: Mapped[str | None] = mapped_column(String(20))
    agent_summary: Mapped[str | None] = mapped_column(Text)
    latest_version: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime())
    # Set by an operator: an unlisted component is hidden from customers and cannot be enabled.
    listed: Mapped[bool] = mapped_column(default=True, server_default=sa_true())

    versions: Mapped[list["ComponentVersion"]] = relationship(
        back_populates="component", cascade="all, delete-orphan"
    )


class ComponentVersion(Base):
    """An indexed release. Immutable snapshot; a moved tag replaces it."""

    __tablename__ = "versions"
    __table_args__ = (UniqueConstraint("component_name", "version", name="uq_versions_component"),)

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    component_name: Mapped[str] = mapped_column(ForeignKey("components.name", ondelete="CASCADE"))
    version: Mapped[str] = mapped_column(String(64))
    tag: Mapped[str] = mapped_column(String(100))
    commit: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20))
    errors: Mapped[list[str]] = mapped_column(JSON, default=list)
    manifest: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    indexed_at: Mapped[datetime] = mapped_column(UTCDateTime())

    component: Mapped[Component] = relationship(back_populates="versions")
    contracts: Mapped[list["Contract"]] = relationship(cascade="all, delete-orphan")
    operations: Mapped[list["Operation"]] = relationship(cascade="all, delete-orphan")
    event_links: Mapped[list["EventLink"]] = relationship(cascade="all, delete-orphan")


class Contract(Base):
    __tablename__ = "contracts"

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    version_id: Mapped[str] = mapped_column(
        ForeignKey("versions.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(20))  # openapi | asyncapi | event
    event_type: Mapped[str | None] = mapped_column(String(200))
    path: Mapped[str] = mapped_column(String(300))
    content: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))


class Operation(Base):
    __tablename__ = "operations"

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    version_id: Mapped[str] = mapped_column(
        ForeignKey("versions.id", ondelete="CASCADE"), index=True
    )
    operation_id: Mapped[str] = mapped_column(String(200))
    method: Mapped[str] = mapped_column(String(10))
    path: Mapped[str] = mapped_column(String(300))
    summary: Mapped[str | None] = mapped_column(Text)


class EventLink(Base):
    """A component version providing or consuming an event type."""

    __tablename__ = "event_links"
    __table_args__ = (Index("ix_event_links_type_role", "event_type", "role"),)

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    version_id: Mapped[str] = mapped_column(
        ForeignKey("versions.id", ondelete="CASCADE"), index=True
    )
    event_type: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(10))  # provides | consumes
    required: Mapped[bool] = mapped_column(default=False)


ENVIRONMENTS = ("test", "production")


class Deployment(Base):
    """Where a component runs: the version currently deployed in one environment.

    Mutable, unlike the version snapshots: a deploy pipeline overwrites it with each release
    (one row per component and environment) and removes it when the component is retired.
    """

    __tablename__ = "deployments"
    __table_args__ = (
        UniqueConstraint("component_name", "environment", name="uq_deployments_component_env"),
    )

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    component_name: Mapped[str] = mapped_column(
        ForeignKey("components.name", ondelete="CASCADE"), index=True
    )
    environment: Mapped[str] = mapped_column(String(20))  # one of ENVIRONMENTS
    version: Mapped[str] = mapped_column(String(64))
    url: Mapped[str | None] = mapped_column(String(300))
    reported_by: Mapped[str] = mapped_column(String(200))
    reported_at: Mapped[datetime] = mapped_column(UTCDateTime())


USER_ROLES = ("user", "admin")
USER_STATUSES = ("pending", "active", "disabled")
ACCESS_LEVELS = ("read", "admin")


class User(Base):
    """A person registered through the account page (sign-up and sign-in are done by Clerk)."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    clerk_user_id: Mapped[str] = mapped_column(String(100), unique=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    first_name: Mapped[str | None] = mapped_column(String(100))
    last_name: Mapped[str | None] = mapped_column(String(100))
    customer_id: Mapped[str] = mapped_column(String(64), unique=True)  # the `tid` of their tokens
    role: Mapped[str] = mapped_column(String(10), default="user")  # one of USER_ROLES
    status: Mapped[str] = mapped_column(String(10))  # one of USER_STATUSES
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    tokens: Mapped[list["UserToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class UserToken(Base):
    """An access token an agent uses on behalf of a user. Only its hash is stored.

    On the catalog itself it only ever reads. ``access`` says what it can ask the catalog to
    sign for the other components: ``read`` or ``admin`` (read and change)."""

    __tablename__ = "user_tokens"

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    prefix: Mapped[str] = mapped_column(String(16))  # first characters, to recognise it in a list
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    access: Mapped[str] = mapped_column(String(10), default="read")  # ACCESS_LEVELS
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    user: Mapped[User] = relationship(back_populates="tokens")


class CustomerModule(Base):
    """A component a customer has chosen to use, and the most its tokens may do there.

    Only the customer (a person signed in with Clerk) writes these rows. The token endpoint
    signs tokens only for components with a row here; ``access`` caps their scope.
    """

    __tablename__ = "customer_modules"
    __table_args__ = (
        UniqueConstraint("customer_id", "component_name", name="uq_customer_modules"),
    )

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(64), index=True)
    component_name: Mapped[str] = mapped_column(
        ForeignKey("components.name", ondelete="CASCADE"), index=True
    )
    access: Mapped[str] = mapped_column(String(10), default="read")  # ACCESS_LEVELS
    enabled_at: Mapped[datetime] = mapped_column(UTCDateTime())
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime())


class TokenExchange(Base):
    """One request for a component token, kept so a customer can see who asked for what.

    Only requests made with a valid agent token are kept (they say whose they are); a request
    with an unknown, revoked or expired token is refused without leaving a row, so nobody can
    fill the table with junk. The agent token itself and the signed token are never stored.
    """

    __tablename__ = "token_exchanges"

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    customer_id: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[str] = mapped_column(String(26))
    token_id: Mapped[str] = mapped_column(String(26))
    audience: Mapped[str] = mapped_column(String(200))
    requested_scope: Mapped[str | None] = mapped_column(String(400))
    granted_scope: Mapped[str | None] = mapped_column(String(400))
    outcome: Mapped[str] = mapped_column(String(30))  # "issued" or the OAuth error code
    detail: Mapped[str | None] = mapped_column(String(300))  # why it was refused
    jti: Mapped[str | None] = mapped_column(String(26))  # the id of the signed token

    __table_args__ = (Index("ix_token_exchanges_customer_id_id", "customer_id", "id"),)
