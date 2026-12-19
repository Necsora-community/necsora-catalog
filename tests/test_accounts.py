import time
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from necsora_core.testing import LocalIssuer
from sqlalchemy import select

from catalog import COMPONENT, accounts
from catalog.account_page import frontend_api
from catalog.models import User, UserToken

# pk_test_ + base64("clerk.example.test$")
PUBLISHABLE_KEY = "pk_test_Y2xlcmsuZXhhbXBsZS50ZXN0JA"
ORIGIN = "https://catalog.test"
ADMIN_EMAIL = "boss@example.test"


@pytest.fixture
def clerk() -> LocalIssuer:
    return LocalIssuer(issuer="https://clerk.example.test")


def session_token(clerk: LocalIssuer, sub="user_1", email="ada@example.test", **claims) -> str:
    now = int(time.time())
    payload = {
        "iss": clerk.issuer,
        "sub": sub,
        "iat": now,
        "exp": now + 60,
        "azp": ORIGIN,
        "email": email,
        "first_name": "Ada",
        "last_name": "Lovelace",
        **claims,
    }
    payload = {k: v for k, v in payload.items() if v is not None}
    return jwt.encode(payload, clerk._key, algorithm="RS256")


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def make_client(settings, issuer, clerk, app_factory):
    def make(**overrides):
        values = settings.model_dump() | {
            "necsora_catalog_clerk_publishable_key": PUBLISHABLE_KEY,
            "necsora_catalog_public_url": ORIGIN,
            "necsora_catalog_admin_emails": ADMIN_EMAIL,
            **overrides,
        }
        app = app_factory(type(settings)(_env_file=None, **values))
        issuer.install(app)
        accounts.attach(app)
        app.state.session_verifier = accounts.SessionVerifier(
            issuer=clerk.issuer, key_resolver=clerk.verifier().key_resolver, origin=ORIGIN
        )
        return app

    return make


@pytest.fixture
def web(make_client):
    app = make_client()
    with TestClient(app, raise_server_exceptions=False) as test_client:
        app.state.indexer.sync()
        test_client.app = app
        yield test_client


def sign_in(web, clerk, **kwargs):
    return web.get("/account/api/me", headers=bearer(session_token(clerk, **kwargs)))


def activate(web, email="ada@example.test"):
    with web.app.state.session_factory() as session:
        user = session.scalar(select(User).where(User.email == email))
        user.status = "active"
        session.commit()


def make_token(web, clerk, name="agent", **kwargs):
    response = web.post(
        "/account/api/tokens",
        json={"name": name, **kwargs},
        headers=bearer(session_token(clerk)),
    )
    return response


def test_frontend_api_comes_from_the_publishable_key():
    assert frontend_api(PUBLISHABLE_KEY) == "clerk.example.test"
    with pytest.raises(ValueError):
        frontend_api("pk_test_bm90YSBob3N0")


def test_page_is_served_with_the_clerk_key(web):
    response = web.get("/account")
    assert response.status_code == 200
    assert "clerk.example.test/npm/@clerk/clerk-js@6/" in response.text
    assert "clerk.example.test/npm/@clerk/ui@1/dist/ui.browser.js" in response.text
    assert PUBLISHABLE_KEY in response.text
    assert response.headers["cache-control"] == "no-store"


def test_page_disabled_without_clerk_key(make_client):
    app = make_client(necsora_catalog_clerk_publishable_key=None)
    with TestClient(app, raise_server_exceptions=False) as c:
        assert c.get("/account").status_code == 404


def test_account_routes_are_not_in_the_contract(web):
    paths = web.get("/openapi.json").json()["paths"]
    assert not [p for p in paths if p.startswith("/account")]


def test_first_sign_in_registers_a_pending_user(web, clerk):
    response = sign_in(web, clerk)
    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "ada@example.test"
    assert (body["firstName"], body["lastName"]) == ("Ada", "Lovelace")
    assert (body["role"], body["status"]) == ("user", "pending")


def test_admin_email_is_active_administrator(web, clerk):
    body = sign_in(web, clerk, sub="user_admin", email=ADMIN_EMAIL).json()
    assert (body["role"], body["status"]) == ("admin", "active")


def test_approval_can_be_turned_off(make_client, clerk):
    app = make_client(necsora_catalog_require_approval=False)
    with TestClient(app, raise_server_exceptions=False) as c:
        assert sign_in(c, clerk).json()["status"] == "active"


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer nonsense"}],
)
def test_account_api_needs_a_session(web, headers):
    assert web.get("/account/api/me", headers=headers).status_code == 401


def test_session_from_another_issuer_or_site_is_refused(web, clerk):
    other = LocalIssuer(issuer="https://clerk.example.test")  # same issuer, other key
    forged = session_token(other)
    assert web.get("/account/api/me", headers=bearer(forged)).status_code == 401
    assert sign_in(web, clerk, azp="https://evil.test").status_code == 401


def test_session_without_email_or_with_unverified_email_is_refused(web, clerk):
    assert sign_in(web, clerk, email=None).status_code == 403
    assert sign_in(web, clerk, email_verified=False).status_code == 403


def test_expired_session_is_refused(web, clerk):
    token = session_token(clerk, exp=int(time.time()) - 600)
    assert web.get("/account/api/me", headers=bearer(token)).status_code == 401


def test_pending_user_cannot_create_tokens(web, clerk):
    assert make_token(web, clerk).status_code == 403


def test_agent_token_reads_the_catalog_and_the_mcp_endpoint(web, clerk):
    sign_in(web, clerk)
    activate(web)
    created = make_token(web, clerk, name="support-agent")
    assert created.status_code == 201
    token = created.json()["token"]
    assert token.startswith("ncat_")

    response = web.get("/v1/components", headers=bearer(token))
    assert response.status_code == 200
    assert web.get("/v1/components/necsora-catalog", headers=bearer(token)).status_code in (
        200,
        404,
    )
    mcp = web.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={
            **bearer(token),
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
    )
    assert mcp.status_code == 200
    assert "searchComponents" in mcp.text


def test_agent_token_is_read_only(web, clerk):
    sign_in(web, clerk)
    activate(web)
    token = make_token(web, clerk).json()["token"]
    assert web.post("/v1/syncs", json={}, headers=bearer(token)).status_code == 403
    put = web.put(
        "/v1/components/identity/deployments/test",
        json={"version": "1.0.0"},
        headers=bearer(token),
    )
    assert put.status_code == 403
    # and it is no good for the account API, so an agent cannot mint tokens
    assert web.get("/account/api/me", headers=bearer(token)).status_code == 401


def test_only_the_hash_is_stored(web, clerk):
    sign_in(web, clerk)
    activate(web)
    token = make_token(web, clerk).json()["token"]
    with web.app.state.session_factory() as session:
        row = session.scalars(select(UserToken)).one()
        assert row.token_hash == accounts.hash_token(token)
        assert token not in (row.token_hash, row.prefix, row.name)
    listed = web.get("/account/api/tokens", headers=bearer(session_token(clerk))).json()
    assert "token" not in listed["items"][0]


def test_revoked_token_stops_working(web, clerk):
    sign_in(web, clerk)
    activate(web)
    created = make_token(web, clerk).json()
    headers = bearer(session_token(clerk))
    assert web.get("/v1/components", headers=bearer(created["token"])).status_code == 200
    assert web.delete(f"/account/api/tokens/{created['id']}", headers=headers).status_code == 204
    assert web.get("/v1/components", headers=bearer(created["token"])).status_code == 401


def test_expired_token_is_refused(web, clerk):
    sign_in(web, clerk)
    activate(web)
    token = make_token(web, clerk).json()["token"]
    with web.app.state.session_factory() as session:
        row = session.scalars(select(UserToken)).one()
        row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        session.commit()
    assert web.get("/v1/components", headers=bearer(token)).status_code == 401


def test_unknown_token_is_refused(web):
    assert web.get("/v1/components", headers=bearer("ncat_nothing")).status_code == 401


def test_disabling_a_user_stops_their_tokens(web, clerk):
    sign_in(web, clerk)
    activate(web)
    token = make_token(web, clerk).json()["token"]
    admin = bearer(session_token(clerk, sub="user_admin", email=ADMIN_EMAIL))
    users = web.get("/account/api/users", headers=admin).json()["items"]
    ada = next(u for u in users if u["email"] == "ada@example.test")
    patched = web.patch(
        f"/account/api/users/{ada['id']}", json={"status": "disabled"}, headers=admin
    )
    assert patched.status_code == 200
    assert web.get("/v1/components", headers=bearer(token)).status_code == 401
    assert make_token(web, clerk).status_code == 403


def test_admin_approves_a_pending_user(web, clerk):
    sign_in(web, clerk)
    admin = bearer(session_token(clerk, sub="user_admin", email=ADMIN_EMAIL))
    users = web.get("/account/api/users", headers=admin).json()["items"]
    ada = next(u for u in users if u["email"] == "ada@example.test")
    assert ada["status"] == "pending"
    web.patch(f"/account/api/users/{ada['id']}", json={"status": "active"}, headers=admin)
    assert make_token(web, clerk).status_code == 201


def test_ordinary_users_cannot_manage_users(web, clerk):
    sign_in(web, clerk)
    activate(web)
    headers = bearer(session_token(clerk))
    assert web.get("/account/api/users", headers=headers).status_code == 403


def test_admin_cannot_change_themselves(web, clerk):
    admin = bearer(session_token(clerk, sub="user_admin", email=ADMIN_EMAIL))
    me = web.get("/account/api/me", headers=admin).json()
    assert (
        web.patch(
            f"/account/api/users/{me['id']}", json={"status": "disabled"}, headers=admin
        ).status_code
        == 403
    )


def test_nobody_revokes_another_persons_token(web, clerk):
    sign_in(web, clerk)
    activate(web)
    created = make_token(web, clerk).json()
    other = bearer(session_token(clerk, sub="user_2", email="bob@example.test"))
    assert web.delete(f"/account/api/tokens/{created['id']}", headers=other).status_code == 404


def test_token_lifetime_is_limited(web, clerk):
    sign_in(web, clerk)
    activate(web)
    assert make_token(web, clerk, days=9999).status_code == 403
    assert make_token(web, clerk, days=0).status_code == 422


def test_oidc_tokens_still_work(web, issuer):
    headers = issuer.headers(scopes=[f"{COMPONENT}:read"])
    assert web.get("/v1/components", headers=headers).status_code == 200
