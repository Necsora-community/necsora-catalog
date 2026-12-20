"""Account page and its API: not part of the public contract (no OpenAPI, no MCP tools).

An agent can never create tokens: only a person with a Clerk session can.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from necsora_core import Forbidden, NotFound
from necsora_core.errors import Unauthorized
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .. import account_page, accounts, modules
from ..db import get_session
from ..models import Component, TokenExchange, User, UserToken

router = APIRouter(prefix="/account")
_bearer = HTTPBearer(auto_error=False, description="Clerk session token")
SessionDep = Annotated[Session, Depends(get_session)]


class Out(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


class Me(Out):
    id: str
    email: str
    first_name: str | None
    last_name: str | None
    customer_id: str
    role: str
    status: str


class TokenInfo(Out):
    id: str
    name: str
    prefix: str
    access: str
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class TokenCreated(TokenInfo):
    token: str


class TokenList(Out):
    items: list[TokenInfo]


class UserList(Out):
    items: list[Me]


class Module(Out):
    name: str
    description: str | None
    tags: list[str]
    maturity: str | None
    latest_version: str | None
    agent_summary: str | None
    cost: dict[str, Any] | None
    enabled: bool
    access: str | None
    enabled_at: datetime | None


class ModuleList(Out):
    items: list[Module]


class ModuleChoice(BaseModel):
    access: Literal["read", "admin"] = "read"


class Listing(BaseModel):
    listed: bool


class ExchangeInfo(Out):
    id: str
    at: datetime
    token_name: str | None
    audience: str
    requested_scope: str | None
    granted_scope: str | None
    outcome: str
    detail: str | None


class ExchangeList(Out):
    items: list[ExchangeInfo]
    next_cursor: str | None


class NewToken(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    days: int | None = Field(default=None, ge=1)
    access: Literal["read", "admin"] = "read"


class UserUpdate(BaseModel):
    status: Literal["active", "disabled"] | None = None
    role: Literal["user", "admin"] | None = None


def _enabled(request: Request) -> str:
    key = request.app.state.settings.necsora_catalog_clerk_publishable_key
    if not key:
        raise NotFound("The account page is not enabled")
    return key


@router.get("", include_in_schema=False, response_class=HTMLResponse)
def page(request: Request) -> HTMLResponse:
    settings = request.app.state.settings
    html = account_page.render(_enabled(request), settings.necsora_catalog_token_default_days)
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


async def current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    session: SessionDep,
) -> User:
    _enabled(request)
    verifier: accounts.SessionVerifier | None = request.app.state.session_verifier
    if verifier is None or credentials is None or credentials.scheme.lower() != "bearer":
        raise Unauthorized("Sign in first")
    identity = await run_in_threadpool(verifier.verify, credentials.credentials)
    settings = request.app.state.settings
    return await run_in_threadpool(
        accounts.sign_in,
        session,
        identity,
        admin_emails=settings.admin_emails,
        require_approval=settings.necsora_catalog_require_approval,
    )


CurrentUser = Annotated[User, Depends(current_user)]


def current_admin(user: CurrentUser) -> User:
    if user.role != "admin" or user.status != "active":
        raise Forbidden("Administrators only")
    return user


CurrentAdmin = Annotated[User, Depends(current_admin)]


@router.get("/api/me", include_in_schema=False)
def me(user: CurrentUser) -> Me:
    return Me.model_validate(user)


@router.get("/api/tokens", include_in_schema=False)
def list_tokens(user: CurrentUser, session: SessionDep) -> TokenList:
    rows = session.scalars(
        select(UserToken).where(UserToken.user_id == user.id).order_by(UserToken.id.desc())
    )
    return TokenList(items=[TokenInfo.model_validate(r) for r in rows])


@router.post("/api/tokens", include_in_schema=False, status_code=201)
def create_token(
    body: NewToken, user: CurrentUser, session: SessionDep, request: Request
) -> TokenCreated:
    settings = request.app.state.settings
    row, token = accounts.create_token(
        session,
        user,
        name=body.name.strip(),
        days=body.days or settings.necsora_catalog_token_default_days,
        max_days=settings.necsora_catalog_token_max_days,
        access=body.access,
    )
    return TokenCreated(**TokenInfo.model_validate(row).model_dump(), token=token)


@router.delete("/api/tokens/{token_id}", include_in_schema=False, status_code=204)
def revoke_token(token_id: str, user: CurrentUser, session: SessionDep) -> Response:
    accounts.revoke_token(session, user, token_id)
    return Response(status_code=204)


def active_user(user: CurrentUser) -> User:
    if user.status != "active":
        raise Forbidden("Your account is not active")
    return user


ActiveUser = Annotated[User, Depends(active_user)]


@router.get("/api/modules", include_in_schema=False)
def list_modules(user: ActiveUser, session: SessionDep) -> ModuleList:
    """Every component a customer can use, its cost policy and what this customer chose."""
    return ModuleList(items=[Module(**m) for m in modules.catalog_for(session, user.customer_id)])


@router.put("/api/modules/{name}", include_in_schema=False)
def enable_module(name: str, body: ModuleChoice, user: ActiveUser, session: SessionDep) -> Module:
    modules.enable(session, user.customer_id, name, body.access)
    chosen = {m["name"]: m for m in modules.catalog_for(session, user.customer_id)}
    return Module(**chosen[name])


@router.delete("/api/modules/{name}", include_in_schema=False, status_code=204)
def disable_module(name: str, user: ActiveUser, session: SessionDep) -> Response:
    modules.disable(session, user.customer_id, name)
    return Response(status_code=204)


@router.get("/api/exchanges", include_in_schema=False)
def list_exchanges(
    user: ActiveUser,
    session: SessionDep,
    outcome: Annotated[Literal["issued", "refused"] | None, Query()] = None,
    cursor: Annotated[str | None, Query(max_length=26)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ExchangeList:
    """The requests for component tokens made with this person's agent tokens, newest first."""
    query = select(TokenExchange).where(TokenExchange.customer_id == user.customer_id)
    if outcome == "issued":
        query = query.where(TokenExchange.outcome == "issued")
    elif outcome == "refused":
        query = query.where(TokenExchange.outcome != "issued")
    if cursor:
        query = query.where(TokenExchange.id < cursor)
    rows = list(session.scalars(query.order_by(TokenExchange.id.desc()).limit(limit + 1)))
    page = rows[:limit]
    names = dict(
        session.execute(
            select(UserToken.id, UserToken.name).where(UserToken.id.in_({r.token_id for r in page}))
        ).all()
    )
    return ExchangeList(
        items=[
            ExchangeInfo(
                id=r.id,
                at=r.at,
                token_name=names.get(r.token_id),
                audience=r.audience,
                requested_scope=r.requested_scope,
                granted_scope=r.granted_scope,
                outcome=r.outcome,
                detail=r.detail,
            )
            for r in page
        ],
        next_cursor=page[-1].id if len(rows) > limit else None,
    )


@router.get("/api/admin/modules", include_in_schema=False)
def admin_modules(admin: CurrentAdmin, session: SessionDep) -> dict[str, list[dict[str, Any]]]:
    """All components with their listing flag, hidden ones included."""
    rows = session.scalars(select(Component).order_by(Component.name))
    return {
        "items": [
            {"name": c.name, "listed": c.listed, "latestVersion": c.latest_version} for c in rows
        ]
    }


@router.put("/api/admin/modules/{name}/listing", include_in_schema=False)
def set_listing(name: str, body: Listing, admin: CurrentAdmin, session: SessionDep) -> Listing:
    modules.set_listed(session, name, body.listed)
    return body


@router.get("/api/users", include_in_schema=False)
def list_users(admin: CurrentAdmin, session: SessionDep) -> UserList:
    rows = session.scalars(select(User).order_by(User.created_at))
    return UserList(items=[Me.model_validate(u) for u in rows])


@router.patch("/api/users/{user_id}", include_in_schema=False)
def update_user(user_id: str, body: UserUpdate, admin: CurrentAdmin, session: SessionDep) -> Me:
    user = session.get(User, user_id)
    if user is None:
        raise NotFound("User not found")
    if user.id == admin.id:
        raise Forbidden("You cannot change your own role or status")
    if body.status is not None:
        user.status = body.status
    if body.role is not None:
        user.role = body.role
    session.commit()
    return Me.model_validate(user)
