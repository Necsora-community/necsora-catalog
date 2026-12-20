import time
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from necsora_core.testing import LocalIssuer
from sqlalchemy import func, select

from catalog import COMPONENT, accounts
from catalog.account_page import frontend_api
from catalog.models import Component, TokenExchange, User, UserToken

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


def make_token(web, clerk, name="agent", who=None, **kwargs):
    response = web.post(
        "/account/api/tokens",
        json={"name": name, **kwargs},
        headers=bearer(session_token(clerk, **(who or {}))),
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


# --- the catalog as token issuer ---------------------------------------------------------


@pytest.fixture
def issuing(make_client, tmp_path):
    from catalog.signing import generate_pem

    key = tmp_path / "signing-key.pem"
    key.write_bytes(generate_pem())
    app = make_client(necsora_catalog_signing_key_file=str(key))
    with TestClient(app, raise_server_exceptions=False) as test_client:
        app.state.indexer.sync()
        test_client.app = app
        yield test_client


GRANT = "urn:ietf:params:oauth:grant-type:token-exchange"


def turn_on(web, clerk, name, access="admin", **who):
    return web.put(
        f"/account/api/modules/{name}",
        json={"access": access},
        headers=bearer(session_token(clerk, **who)),
    )


def agent_token(web, clerk, email="ada@example.test", sub="user_1", modules="admin", **kwargs):
    """A token for an active person who has turned on every module (at ``modules`` access)."""
    who = {"sub": sub, "email": email}
    sign_in(web, clerk, **who)
    activate(web, email)
    response = make_token(web, clerk, who=who, **kwargs)
    assert response.status_code == 201, response.text
    if modules:
        listing = web.get("/account/api/modules", headers=bearer(session_token(clerk, **who)))
        for item in listing.json()["items"]:
            assert turn_on(web, clerk, item["name"], modules, **who).status_code == 200
    return response.json()["token"]


def exchange(web, token, audience="necsora-identity", **extra):
    form = {"grant_type": GRANT, "subject_token": token, "audience": audience, **extra}
    return web.post("/oauth/token", data=form)


@pytest.fixture
def audience(issuing):
    """The name of a component the catalog knows, other than the catalog itself."""
    from catalog.models import Component

    with issuing.app.state.session_factory() as session:
        return next(c.name for c in session.scalars(select(Component)) if c.name != COMPONENT)


def test_discovery_and_public_keys(issuing):
    config = issuing.get("/.well-known/openid-configuration").json()
    assert config["issuer"] == ORIGIN
    assert config["jwks_uri"] == f"{ORIGIN}/.well-known/jwks.json"
    assert config["token_endpoint"] == f"{ORIGIN}/oauth/token"
    keys = issuing.get("/.well-known/jwks.json").json()["keys"]
    assert len(keys) == 1
    assert keys[0]["kty"] == "EC" and keys[0]["alg"] == "ES256" and keys[0]["kid"]
    assert "d" not in keys[0]  # never the private part


def test_issuing_is_off_without_a_key(web):
    assert web.get("/.well-known/jwks.json").status_code == 503
    assert web.get("/.well-known/openid-configuration").status_code == 503
    assert exchange(web, "ncat_x").status_code == 503


def test_oauth_routes_are_not_in_the_contract(issuing):
    paths = issuing.get("/openapi.json").json()["paths"]
    assert not [p for p in paths if p.startswith(("/oauth", "/.well-known"))]


def test_every_person_gets_their_own_customer_tenant(web, clerk):
    first = sign_in(web, clerk, sub="user_1", email="a@example.test").json()
    second = sign_in(web, clerk, sub="user_2", email="b@example.test").json()
    again = sign_in(web, clerk, sub="user_1", email="a@example.test").json()
    assert first["customerId"].startswith("c_") and len(first["customerId"]) == 22
    assert first["customerId"] != second["customerId"]
    assert again["customerId"] == first["customerId"]


def test_exchange_gives_a_signed_token_a_component_accepts(issuing, clerk, audience):
    from necsora_core.auth import TokenVerifier

    token = agent_token(issuing, clerk)
    me = sign_in(issuing, clerk).json()
    response = exchange(issuing, token, audience)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "Bearer" and body["expires_in"] == 3600
    assert body["scope"] == f"{audience}:read"
    assert response.headers["cache-control"] == "no-store"

    # a component verifies it exactly as it verifies any OIDC token: with the published keys
    jwks = jwt.PyJWKSet.from_dict(issuing.get("/.well-known/jwks.json").json())
    verifier = TokenVerifier(
        issuer=ORIGIN,
        audience=audience,
        key_resolver=lambda t: jwks[jwt.get_unverified_header(t)["kid"]].key,
    )
    principal = verifier.verify(body["access_token"])
    assert principal.customer_id == me["customerId"]
    assert principal.scopes == {f"{audience}:read"}
    assert principal.subject == f"user:{me['id']}"
    assert principal.actor.startswith("token:")
    claims = principal.claims
    assert claims["exp"] - claims["iat"] == 3600 and claims["jti"]
    assert "email" not in claims  # components do not need to know it


def test_other_audiences_and_tampered_tokens_are_refused(issuing, clerk, audience):
    from necsora_core.auth import TokenVerifier
    from necsora_core.errors import Unauthorized

    token = agent_token(issuing, clerk)
    access = exchange(issuing, token, audience).json()["access_token"]
    jwks = jwt.PyJWKSet.from_dict(issuing.get("/.well-known/jwks.json").json())
    resolver = lambda t: jwks[jwt.get_unverified_header(t)["kid"]].key  # noqa: E731
    elsewhere = TokenVerifier(issuer=ORIGIN, audience="another-component", key_resolver=resolver)
    with pytest.raises(Unauthorized):
        elsewhere.verify(access)
    forged = access[:-4] + ("AAAA" if not access.endswith("AAAA") else "BBBB")
    with pytest.raises(Unauthorized):
        TokenVerifier(issuer=ORIGIN, audience=audience, key_resolver=resolver).verify(forged)


def test_a_read_token_cannot_get_admin_scope(issuing, clerk, audience):
    token = agent_token(issuing, clerk)
    response = exchange(issuing, token, audience, scope=f"{audience}:admin")
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_scope"
    assert exchange(issuing, token, audience, scope="somebody-else:read").status_code == 400


def test_an_admin_token_can_get_read_and_admin_or_just_one(issuing, clerk, audience):
    token = agent_token(issuing, clerk, access="admin")
    assert exchange(issuing, token, audience).json()["scope"] == f"{audience}:admin {audience}:read"
    only = exchange(issuing, token, audience, scope=f"{audience}:read")
    assert only.json()["scope"] == f"{audience}:read"


def test_admin_access_still_only_reads_on_the_catalog(issuing, clerk):
    token = agent_token(issuing, clerk, access="admin")
    assert issuing.get("/v1/components", headers=bearer(token)).status_code == 200
    assert issuing.post("/v1/syncs", headers=bearer(token)).status_code == 403


def test_access_must_be_read_or_admin(issuing, clerk):
    sign_in(issuing, clerk)
    activate(issuing)
    assert make_token(issuing, clerk, access="root").status_code == 422
    listed = issuing.get("/account/api/tokens", headers=bearer(session_token(clerk))).json()
    assert listed["items"] == []


def test_unknown_audience_and_the_catalog_itself_are_refused(issuing, clerk):
    token = agent_token(issuing, clerk)
    for audience in ("not-a-component", COMPONENT):
        response = exchange(issuing, token, audience)
        assert response.status_code == 400 and response.json()["error"] == "invalid_target"


def test_exchange_refuses_bad_requests(issuing, clerk, audience):
    token = agent_token(issuing, clerk)
    assert issuing.post("/oauth/token", data={"grant_type": "password"}).json()["error"] == (
        "unsupported_grant_type"
    )
    missing = issuing.post("/oauth/token", data={"grant_type": GRANT, "audience": audience})
    assert missing.json()["error"] == "invalid_request"
    for bad in ("ncat_wrong", "not-an-agent-token"):
        response = exchange(issuing, bad, audience)
        assert response.status_code == 401 and response.json()["error"] == "invalid_grant"
    assert exchange(issuing, token, audience).status_code == 200


def test_revoked_expired_and_disabled_tokens_cannot_be_exchanged(issuing, clerk, audience):
    token = agent_token(issuing, clerk)
    with issuing.app.state.session_factory() as session:
        row = session.scalar(select(UserToken))
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        session.commit()
    assert exchange(issuing, token, audience).status_code == 401
    with issuing.app.state.session_factory() as session:
        row = session.scalar(select(UserToken))
        row.expires_at = datetime.now(UTC) + timedelta(days=1)
        row.revoked_at = datetime.now(UTC)
        session.commit()
    assert exchange(issuing, token, audience).status_code == 401
    with issuing.app.state.session_factory() as session:
        row = session.scalar(select(UserToken))
        row.revoked_at = None
        row.user.status = "disabled"
        session.commit()
    assert exchange(issuing, token, audience).status_code == 401


def test_a_rotated_key_stays_published_until_removed(make_client, tmp_path):
    from catalog.signing import SigningKeys, generate_pem

    old, new = tmp_path / "old.pem", tmp_path / "new.pem"
    old.write_bytes(generate_pem())
    new.write_bytes(generate_pem())
    only_old = SigningKeys.from_files(str(old))
    rotated = SigningKeys.from_files(str(new), str(old))
    assert rotated.kid != only_old.kid
    assert [k["kid"] for k in rotated.jwks()["keys"]] == [rotated.kid, only_old.kid]
    token = only_old.sign({"sub": "x"})  # signed before the rotation
    keys = jwt.PyJWKSet.from_dict(rotated.jwks())
    key = keys[jwt.get_unverified_header(token)["kid"]].key
    assert jwt.decode(token, key, algorithms=["ES256"])["sub"] == "x"


def test_a_bad_signing_key_is_a_clear_error(tmp_path):
    from catalog.signing import SigningKeyError, SigningKeys

    bad = tmp_path / "bad.pem"
    bad.write_text("not a key")
    with pytest.raises(SigningKeyError):
        SigningKeys.from_files(str(bad))
    with pytest.raises(SigningKeyError):
        SigningKeys.from_files(str(tmp_path / "missing.pem"))


# --- the modules a customer chooses ------------------------------------------------------


def modules_of(web, clerk, **kwargs):
    response = web.get("/account/api/modules", headers=bearer(session_token(clerk, **kwargs)))
    assert response.status_code == 200, response.text
    return {m["name"]: m for m in response.json()["items"]}


def test_nothing_is_turned_on_at_first_and_the_catalog_is_not_offered(issuing, clerk, audience):
    sign_in(issuing, clerk)
    activate(issuing)
    listed = modules_of(issuing, clerk)
    assert audience in listed and COMPONENT not in listed
    assert all(not m["enabled"] and m["access"] is None for m in listed.values())


def test_the_list_shows_the_cost_policy_of_the_latest_version(issuing, clerk, audience):
    from catalog.models import ComponentVersion

    sign_in(issuing, clerk)
    activate(issuing)
    cost = {"model": "usage", "currency": "EUR", "price": 0.02, "unit": "run"}
    with issuing.app.state.session_factory() as session:
        component = session.get(Component, audience)
        version = session.scalar(
            select(ComponentVersion).where(
                ComponentVersion.component_name == audience,
                ComponentVersion.version == component.latest_version,
            )
        )
        version.manifest = {**version.manifest, "cost": cost}
        session.commit()
    assert modules_of(issuing, clerk)[audience]["cost"] == cost


def test_a_token_gets_nothing_for_a_module_that_is_not_turned_on(issuing, clerk, audience):
    token = agent_token(issuing, clerk, modules=None)
    response = exchange(issuing, token, audience)
    assert response.status_code == 403 and response.json()["error"] == "invalid_target"
    assert turn_on(issuing, clerk, audience, "read").status_code == 200
    assert exchange(issuing, token, audience).status_code == 200


def test_turning_a_module_off_stops_new_tokens(issuing, clerk, audience):
    token = agent_token(issuing, clerk)
    assert exchange(issuing, token, audience).status_code == 200
    response = issuing.delete(
        f"/account/api/modules/{audience}", headers=bearer(session_token(clerk))
    )
    assert response.status_code == 204
    assert exchange(issuing, token, audience).status_code == 403
    assert not modules_of(issuing, clerk)[audience]["enabled"]


def test_the_chosen_access_caps_what_an_admin_token_gets(issuing, clerk, audience):
    token = agent_token(issuing, clerk, access="admin", modules="read")
    assert exchange(issuing, token, audience).json()["scope"] == f"{audience}:read"
    refused = exchange(issuing, token, audience, scope=f"{audience}:admin")
    assert refused.status_code == 400 and refused.json()["error"] == "invalid_scope"
    assert turn_on(issuing, clerk, audience, "admin").status_code == 200
    both = exchange(issuing, token, audience).json()["scope"]
    assert both == f"{audience}:admin {audience}:read"
    assert modules_of(issuing, clerk)[audience]["access"] == "admin"


def test_a_read_token_stays_read_even_if_the_module_allows_more(issuing, clerk, audience):
    token = agent_token(issuing, clerk, access="read", modules="admin")
    assert exchange(issuing, token, audience).json()["scope"] == f"{audience}:read"


def test_choices_are_per_customer(issuing, clerk, audience):
    mine = agent_token(issuing, clerk, email="a@example.test", sub="user_1")
    other = agent_token(issuing, clerk, email="b@example.test", modules=None, sub="user_2")
    assert exchange(issuing, mine, audience).status_code == 200
    assert exchange(issuing, other, audience).status_code == 403


def test_a_hidden_module_cannot_be_turned_on_or_used(issuing, clerk, audience):
    admin = {"sub": "user_admin", "email": ADMIN_EMAIL}
    sign_in(issuing, clerk, **admin)
    token = agent_token(issuing, clerk)
    assert exchange(issuing, token, audience).status_code == 200

    hide = issuing.put(
        f"/account/api/admin/modules/{audience}/listing",
        json={"listed": False},
        headers=bearer(session_token(clerk, **admin)),
    )
    assert hide.status_code == 200
    assert audience not in modules_of(issuing, clerk)
    assert turn_on(issuing, clerk, audience).status_code == 404
    assert exchange(issuing, token, audience).status_code == 403

    show = issuing.put(
        f"/account/api/admin/modules/{audience}/listing",
        json={"listed": True},
        headers=bearer(session_token(clerk, **admin)),
    )
    assert show.status_code == 200
    assert exchange(issuing, token, audience).status_code == 200


def test_only_administrators_change_visibility(issuing, clerk, audience):
    sign_in(issuing, clerk)
    activate(issuing)
    response = issuing.put(
        f"/account/api/admin/modules/{audience}/listing",
        json={"listed": False},
        headers=bearer(session_token(clerk)),
    )
    assert response.status_code == 403


def test_module_choices_need_a_signed_in_active_person(issuing, clerk, audience):
    assert issuing.get("/account/api/modules").status_code == 401
    token = agent_token(issuing, clerk)
    # an agent token is not a session: agents cannot turn modules on for themselves
    assert issuing.put(
        f"/account/api/modules/{audience}", json={"access": "admin"}, headers=bearer(token)
    ).status_code in (401, 403)
    sign_in(issuing, clerk, sub="user_9", email="new@example.test")  # still pending
    assert (
        issuing.put(
            f"/account/api/modules/{audience}",
            json={"access": "read"},
            headers=bearer(session_token(clerk, sub="user_9", email="new@example.test")),
        ).status_code
        == 403
    )
    bad = issuing.put(
        f"/account/api/modules/{audience}",
        json={"access": "root"},
        headers=bearer(session_token(clerk)),
    )
    assert bad.status_code == 422
    unknown = issuing.put(
        "/account/api/modules/not-a-component",
        json={"access": "read"},
        headers=bearer(session_token(clerk)),
    )
    assert unknown.status_code == 404


# ---- the list of token requests ----------------------------------------------------------


def exchanges_of(web, clerk, **who):
    response = web.get("/account/api/exchanges", headers=bearer(session_token(clerk, **who)))
    assert response.status_code == 200, response.text
    return response.json()


def test_token_requests_are_listed_for_their_owner(issuing, clerk, audience):
    token = agent_token(issuing, clerk, modules=None)
    exchange(issuing, token, audience)  # refused: the module is not turned on
    assert turn_on(issuing, clerk, audience, "read").status_code == 200
    exchange(issuing, token, audience)
    exchange(issuing, token, "does-not-exist")

    items = exchanges_of(issuing, clerk)["items"]
    assert [(i["audience"], i["outcome"]) for i in items] == [
        ("does-not-exist", "invalid_target"),
        (audience, "issued"),
        (audience, "invalid_target"),
    ]
    assert items[1]["grantedScope"] == f"{audience}:read" and items[1]["tokenName"] == "agent"
    assert "not turned on" in items[2]["detail"]
    assert "ncat_" not in str(items)  # never the token


def test_a_refused_scope_is_listed_with_what_was_asked(issuing, clerk, audience):
    token = agent_token(issuing, clerk, modules="read")
    exchange(issuing, token, audience, scope=f"{audience}:admin")
    (item,) = exchanges_of(issuing, clerk)["items"]
    assert item["outcome"] == "invalid_scope" and item["requestedScope"] == f"{audience}:admin"
    assert item["grantedScope"] is None


def test_customers_see_only_their_own_requests(issuing, clerk, audience):
    ada = agent_token(issuing, clerk)
    grace = agent_token(issuing, clerk, email="grace@example.test", sub="user_2")
    exchange(issuing, ada, audience)
    exchange(issuing, grace, audience)
    exchange(issuing, grace, audience)
    assert len(exchanges_of(issuing, clerk)["items"]) == 1
    assert len(exchanges_of(issuing, clerk, sub="user_2", email="grace@example.test")["items"]) == 2


def test_unknown_tokens_leave_no_trace_and_cannot_fill_the_table(issuing, clerk, audience):
    exchange(issuing, "ncat_" + "x" * 40, audience)
    exchange(issuing, "junk", audience)
    agent_token(issuing, clerk)
    assert exchanges_of(issuing, clerk)["items"] == []
    with issuing.app.state.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(TokenExchange)) == 0


def test_token_requests_can_be_filtered_and_paged(issuing, clerk, audience):
    token = agent_token(issuing, clerk)
    for _ in range(3):
        exchange(issuing, token, audience)
    exchange(issuing, token, "nope")
    headers = bearer(session_token(clerk))
    first = issuing.get("/account/api/exchanges", params={"limit": 3}, headers=headers).json()
    assert len(first["items"]) == 3 and first["nextCursor"]
    rest = issuing.get(
        "/account/api/exchanges", params={"cursor": first["nextCursor"]}, headers=headers
    ).json()
    assert len(rest["items"]) == 1 and rest["nextCursor"] is None
    refused = issuing.get("/account/api/exchanges", params={"outcome": "refused"}, headers=headers)
    assert [i["audience"] for i in refused.json()["items"]] == ["nope"]


def test_old_token_requests_are_purged(issuing, clerk, audience, monkeypatch):

    token = agent_token(issuing, clerk)
    with issuing.app.state.session_factory() as session:
        row = session.scalar(select(User).where(User.email == "ada@example.test")).tokens[0]
        session.add(
            TokenExchange(
                id="01A00000000000000000000000",
                at=accounts.now() - timedelta(days=200),
                customer_id=row.user.customer_id,
                user_id=row.user.id,
                token_id=row.id,
                audience="old",
                outcome="issued",
            )
        )
        session.commit()
    monkeypatch.setattr(accounts, "_last_purge", float("-inf"))
    exchange(issuing, token, audience)
    audiences = [i["audience"] for i in exchanges_of(issuing, clerk)["items"]]
    assert audiences == [audience]


def test_token_requests_need_a_signed_in_active_person(issuing, clerk):
    assert issuing.get("/account/api/exchanges").status_code == 401
    sign_in(issuing, clerk, sub="user_9", email="new@example.test")  # pending
    response = issuing.get(
        "/account/api/exchanges",
        headers=bearer(session_token(clerk, sub="user_9", email="new@example.test")),
    )
    assert response.status_code == 403
