"""People, their customer tenant and their agent tokens.

People sign up and sign in with Clerk (on the account page). The catalog keeps its own record
of each person, gives them a **customer tenant** (the ``tid`` of the tokens issued for them)
and issues the tokens an agent presents on the person's behalf. Only the SHA-256 of a token is
stored. On the catalog an agent token only reads; it can also be exchanged for a short-lived
signed token for another component (see ``exchange``).
"""

from __future__ import annotations

import hashlib
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from fastapi import FastAPI
from necsora_core import Forbidden, NotFound, Principal, new_ulid
from necsora_core.errors import Unauthorized
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from . import COMPONENT, modules
from .models import ACCESS_LEVELS, Component, TokenExchange, User, UserToken
from .signing import SigningKeys

TOKEN_PREFIX = "ncat_"
READ_SCOPE = f"{COMPONENT}:read"
LAST_USED_RESOLUTION = timedelta(minutes=5)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def now() -> datetime:
    return datetime.now(UTC)


def new_customer_id() -> str:
    """Opaque and short, valid as a tenant identifier (``c_`` and 20 hexadecimal digits)."""
    return "c_" + secrets.token_hex(10)


@dataclass(frozen=True)
class SessionIdentity:
    """What a verified Clerk session says about the person."""

    clerk_user_id: str
    email: str
    first_name: str | None
    last_name: str | None


class SessionVerifier:
    """Verifies Clerk session tokens (signature, issuer, expiry, authorized party)."""

    def __init__(self, *, issuer: str, key_resolver: Any, origin: str | None) -> None:
        self.issuer = issuer
        self.key_resolver = key_resolver
        self.origin = origin.rstrip("/") if origin else None

    def verify(self, token: str) -> SessionIdentity:
        try:
            key = self.key_resolver(token)
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256", "ES256", "EdDSA"],
                issuer=self.issuer,
                leeway=30,
                options={"require": ["exp", "iss", "sub"], "verify_aud": False},
            )
        except jwt.ExpiredSignatureError as exc:
            raise Unauthorized("The session has expired: sign in again") from exc
        except (jwt.PyJWTError, jwt.PyJWKClientError) as exc:
            raise Unauthorized("The session is not valid") from exc
        azp = claims.get("azp")
        if self.origin and azp and azp.rstrip("/") != self.origin:
            raise Unauthorized("The session was issued for another site")
        email = claims.get("email")
        if not isinstance(email, str) or "@" not in email:
            raise Forbidden(
                "The session carries no email: add the email claim to the Clerk session token"
            )
        if claims.get("email_verified") is False:
            raise Forbidden("The email address is not verified")
        return SessionIdentity(
            clerk_user_id=claims["sub"],
            email=email.strip().lower(),
            first_name=_text(claims.get("first_name")),
            last_name=_text(claims.get("last_name")),
        )


def _text(value: Any) -> str | None:
    return value.strip()[:100] or None if isinstance(value, str) else None


def sign_in(
    session: Session,
    identity: SessionIdentity,
    *,
    admin_emails: frozenset[str],
    require_approval: bool,
) -> User:
    """Create the person on first sign-in, refresh their details afterwards."""
    user = session.scalar(select(User).where(User.clerk_user_id == identity.clerk_user_id))
    is_admin = identity.email in admin_emails
    if user is None:
        user = User(
            id=new_ulid(),
            customer_id=new_customer_id(),
            clerk_user_id=identity.clerk_user_id,
            email=identity.email,
            role="admin" if is_admin else "user",
            status="active" if is_admin or not require_approval else "pending",
            created_at=now(),
        )
        session.add(user)
    user.email = identity.email
    user.first_name = identity.first_name
    user.last_name = identity.last_name
    if is_admin and user.status != "disabled":
        user.role, user.status = "admin", "active"
    user.last_login_at = now()
    session.commit()
    return user


def create_token(
    session: Session, user: User, *, name: str, days: int, max_days: int, access: str = "read"
) -> tuple[UserToken, str]:
    if user.status != "active":
        raise Forbidden("Your account is not active yet")
    if access not in ACCESS_LEVELS:
        raise Forbidden(f"Access is one of: {', '.join(ACCESS_LEVELS)}")
    if not 1 <= days <= max_days:
        raise Forbidden(f"A token lasts between 1 and {max_days} days")
    token = new_token()
    row = UserToken(
        id=new_ulid(),
        user_id=user.id,
        name=name,
        prefix=token[: len(TOKEN_PREFIX) + 4],
        token_hash=hash_token(token),
        access=access,
        created_at=now(),
        expires_at=now() + timedelta(days=days),
    )
    session.add(row)
    session.commit()
    return row, token


def revoke_token(session: Session, user: User, token_id: str, *, as_admin: bool = False) -> None:
    row = session.get(UserToken, token_id)
    if row is None or (row.user_id != user.id and not as_admin):
        raise NotFound("Token not found")
    if row.revoked_at is None:
        row.revoked_at = now()
        session.commit()


def find_active_token(session: Session, token: str) -> UserToken:
    """The stored token for a presented one, if it is valid and its owner is active."""
    row = session.scalar(select(UserToken).where(UserToken.token_hash == hash_token(token)))
    moment = now()
    if row is None or row.revoked_at is not None:
        raise Unauthorized("The token is not valid")
    if row.expires_at <= moment:
        raise Unauthorized("The token has expired")
    if row.user.status != "active":
        raise Unauthorized("The account is not active")
    if row.last_used_at is None or moment - row.last_used_at > LAST_USED_RESOLUTION:
        row.last_used_at = moment
        session.commit()
    return row


class UserTokenVerifier:
    """Accepts agent tokens issued by the catalog, and hands anything else to the OIDC verifier.

    It replaces ``app.state.token_verifier``, so it protects the REST API and the MCP endpoint
    alike. On the catalog itself an agent token only ever carries the read scope.
    """

    def __init__(self, inner: Any, session_factory: sessionmaker[Session]) -> None:
        self.inner = inner
        self.session_factory = session_factory

    def verify(self, token: str) -> Principal:
        if not token.startswith(TOKEN_PREFIX):
            return self.inner.verify(token)
        with self.session_factory() as session:
            row = find_active_token(session, token)
            return Principal(
                subject=f"user:{row.user.id}",
                customer_id=row.user.customer_id,
                scopes=frozenset({READ_SCOPE}),
                claims={"email": row.user.email, "token": row.name, "token_id": row.id},
            )


class ExchangeError(Exception):
    """An OAuth error (RFC 6749 section 5.2) for the token endpoint."""

    def __init__(
        self, error: str, description: str, status: int = 400, *, token: UserToken | None = None
    ) -> None:
        super().__init__(description)
        self.error, self.description, self.status = error, description, status
        self.token = token  # the agent token that made the request, once it is known


_last_purge = float("-inf")  # never purged yet
PURGE_EVERY = 3600.0


def exchange(
    session: Session,
    keys: SigningKeys,
    *,
    issuer: str,
    subject_token: str,
    audience: str,
    scope: str | None,
    lifetime: int,
    retention_days: int = 90,
) -> tuple[str, int, str]:
    """Swap an agent token for a short-lived token signed by the catalog for one component.

    The signed token carries the person's customer tenant (``tid``), only scopes of that
    component that the agent token allows, and the agent token as the acting party (``act``).
    Returns (token, seconds it lasts, granted scope).

    Every request made with a valid agent token is kept in ``token_exchanges`` (issued or
    refused, and why) for ``retention_days``.
    """
    try:
        token, seconds, granted, jti, who = _exchange(
            session, keys, issuer, subject_token, audience, scope, lifetime
        )
    except ExchangeError as exc:
        _record(
            session,
            exc.token,
            audience,
            scope,
            None,
            exc.error,
            exc.description,
            None,
            retention_days,
        )
        raise
    _record(session, who, audience, scope, granted, "issued", None, jti, retention_days)
    return token, seconds, granted


def _record(
    session: Session,
    row: UserToken | None,
    audience: str,
    requested: str | None,
    granted: str | None,
    outcome: str,
    detail: str | None,
    jti: str | None,
    retention_days: int,
) -> None:
    global _last_purge
    if row is None:
        return  # nobody to attribute it to
    session.add(
        TokenExchange(
            id=new_ulid(),
            at=now(),
            customer_id=row.user.customer_id,
            user_id=row.user.id,
            token_id=row.id,
            audience=audience[:200],
            requested_scope=requested[:400] if requested else None,
            granted_scope=granted,
            outcome=outcome[:30],
            detail=detail[:300] if detail else None,
            jti=jti,
        )
    )
    if time.monotonic() - _last_purge >= PURGE_EVERY:
        _last_purge = time.monotonic()
        session.execute(
            delete(TokenExchange).where(TokenExchange.at < now() - timedelta(days=retention_days))
        )
    session.commit()


def _exchange(
    session: Session,
    keys: SigningKeys,
    issuer: str,
    subject_token: str,
    audience: str,
    scope: str | None,
    lifetime: int,
) -> tuple[str, int, str, str, UserToken]:
    if not subject_token.startswith(TOKEN_PREFIX):
        raise ExchangeError("invalid_grant", "The subject token is not a catalog agent token", 401)
    try:
        row = find_active_token(session, subject_token)
    except Unauthorized as exc:
        raise ExchangeError("invalid_grant", str(exc), 401) from exc
    if audience == COMPONENT or session.get(Component, audience) is None:
        raise ExchangeError(
            "invalid_target", f"'{audience}' is not a component in the catalog", token=row
        )
    chosen = modules.chosen_access(session, row.user.customer_id, audience)
    if chosen is None:
        raise ExchangeError(
            "invalid_target", f"'{audience}' is not turned on for this customer", 403, token=row
        )
    # What the agent token allows, capped by what the customer chose for this component.
    admin = row.access == "admin" and chosen == "admin"
    allowed = {f"{audience}:read"} | ({f"{audience}:admin"} if admin else set())
    wanted = set(scope.split()) if scope else allowed
    if not wanted <= allowed:
        extra = ", ".join(sorted(wanted - allowed))
        raise ExchangeError("invalid_scope", f"The agent token does not allow: {extra}", token=row)
    moment = now()
    granted = " ".join(sorted(wanted))
    jti = new_ulid()
    claims = {
        "iss": issuer,
        "sub": f"user:{row.user.id}",
        "aud": audience,
        "scope": granted,
        "tid": row.user.customer_id,
        "act": {"sub": f"token:{row.id}"},
        "jti": jti,
        "iat": int(moment.timestamp()),
        "nbf": int(moment.timestamp()),
        "exp": int((moment + timedelta(seconds=lifetime)).timestamp()),
    }
    return keys.sign(claims), lifetime, granted, jti, row


def attach(app: FastAPI) -> None:
    """Make the app accept agent tokens (a no-op when authentication is off)."""
    verifier = app.state.token_verifier
    if verifier is None:
        return
    if isinstance(verifier, UserTokenVerifier):
        verifier = verifier.inner
    app.state.token_verifier = UserTokenVerifier(verifier, app.state.session_factory)
