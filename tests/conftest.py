import pytest
from fastapi.testclient import TestClient
from necsora_core.testing import LocalIssuer

from catalog import COMPONENT, MULTI_TENANT
from catalog.main import build_app
from catalog.settings import Settings

READ = f"{COMPONENT}:read"
WRITE = f"{COMPONENT}:write"


@pytest.fixture
def settings(tmp_path) -> Settings:
    # A file database gives each thread its own connection, like Postgres in production.
    return Settings(
        _env_file=None,
        db_url=f"sqlite:///{tmp_path / 'test.db'}",
        auth_mode="oidc",
        oidc_issuer_url="https://issuer.test",
        oidc_audience=COMPONENT,
    )


@pytest.fixture
def issuer() -> LocalIssuer:
    return LocalIssuer(audience=COMPONENT)


@pytest.fixture
def app_factory():
    return build_app


@pytest.fixture
def client(settings, issuer):
    app = build_app(settings)
    issuer.install(app)
    with TestClient(app, raise_server_exceptions=False) as test_client:  # runs migrations
        yield test_client


@pytest.fixture
def multi_tenant() -> bool:
    return MULTI_TENANT


@pytest.fixture
def auth(issuer):
    """auth(scopes, tenant=...) -> headers with a valid bearer token."""

    def make(*scopes: str, tenant: str = "tenant-a", subject: str = "user-1"):
        return issuer.headers(subject, scopes=scopes, tenant=tenant)

    make.READ = READ
    make.WRITE = WRITE
    return make
