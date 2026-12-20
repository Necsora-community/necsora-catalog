"""The catalog as a token issuer: OIDC discovery, public keys and the token endpoint.

Not part of the public contract (no OpenAPI, no MCP tools). Components verify tokens against
``/.well-known/openid-configuration``; agents call ``POST /oauth/token`` (RFC 8693 token
exchange) with their agent token and the component they want to talk to.
"""

from __future__ import annotations

from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .. import accounts
from ..signing import ALGORITHM

router = APIRouter()
GRANT = "urn:ietf:params:oauth:grant-type:token-exchange"
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _issuer(request: Request) -> str | None:
    url = request.app.state.settings.necsora_catalog_public_url
    return url.rstrip("/") if url and request.app.state.signing_keys else None


def _disabled() -> JSONResponse:
    return JSONResponse(
        {"error": "temporarily_unavailable", "error_description": "Token issuing is not enabled"},
        status_code=503,
    )


@router.get("/.well-known/openid-configuration", include_in_schema=False)
def discovery(request: Request) -> JSONResponse:
    issuer = _issuer(request)
    if issuer is None:
        return _disabled()
    return JSONResponse(
        {
            "issuer": issuer,
            "jwks_uri": f"{issuer}/.well-known/jwks.json",
            "token_endpoint": f"{issuer}/oauth/token",
            "grant_types_supported": [GRANT],
            "response_types_supported": [],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": [ALGORITHM],
            "token_endpoint_auth_methods_supported": ["none"],
        },
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.get("/.well-known/jwks.json", include_in_schema=False)
def jwks(request: Request) -> JSONResponse:
    if _issuer(request) is None:
        return _disabled()
    return JSONResponse(
        request.app.state.signing_keys.jwks(), headers={"Cache-Control": "public, max-age=300"}
    )


def _error(error: str, description: str, status: int = 400) -> JSONResponse:
    headers = {**NO_STORE, **({"WWW-Authenticate": "Bearer"} if status == 401 else {})}
    return JSONResponse(
        {"error": error, "error_description": description}, status_code=status, headers=headers
    )


@router.post("/oauth/token", include_in_schema=False)
async def token(request: Request) -> JSONResponse:
    issuer = _issuer(request)
    if issuer is None:
        return _disabled()
    form = {k: v[0] for k, v in parse_qs((await request.body()).decode(errors="replace")).items()}
    if form.get("grant_type") != GRANT:
        return _error("unsupported_grant_type", f"Only {GRANT} is supported")
    subject_token, audience = form.get("subject_token"), form.get("audience")
    if not subject_token or not audience:
        return _error("invalid_request", "subject_token and audience are required")
    settings = request.app.state.settings

    def run():
        with request.app.state.session_factory() as session:
            return accounts.exchange(
                session,
                request.app.state.signing_keys,
                issuer=issuer,
                subject_token=subject_token,
                audience=audience,
                scope=form.get("scope"),
                lifetime=settings.necsora_catalog_access_token_seconds,
                retention_days=settings.necsora_catalog_exchange_retention_days,
            )

    try:
        access_token, lifetime, granted = await run_in_threadpool(run)
    except accounts.ExchangeError as exc:
        return _error(exc.error, exc.description, exc.status)
    return JSONResponse(
        {
            "access_token": access_token,
            "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
            "token_type": "Bearer",
            "expires_in": lifetime,
            "scope": granted,
        },
        headers=NO_STORE,
    )
