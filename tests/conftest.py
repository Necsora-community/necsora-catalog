import shutil
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from necsora_core.testing import LocalIssuer

from catalog import COMPONENT, MULTI_TENANT
from catalog.main import build_app
from catalog.settings import Settings
from catalog.sources import LocalSource

READ = f"{COMPONENT}:read"
ADMIN = f"{COMPONENT}:admin"
FIXTURES = Path(__file__).parent / "fixtures" / "releases"


@pytest.fixture
def releases(tmp_path) -> Path:
    """A private copy of the fixture releases, so tests can add or change releases."""
    root = tmp_path / "releases"
    shutil.copytree(FIXTURES, root)
    return root


@pytest.fixture
def add_release(releases):
    """add_release(repo, tag, manifest, files={path: text}) writes a new release folder."""

    def add(repo: str, tag: str, manifest: dict, files: dict[str, str] | None = None) -> Path:
        folder = releases / repo / tag
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "component.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False))
        for path, text in (files or {}).items():
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_text(text)
        return folder

    return add


@pytest.fixture
def settings(tmp_path) -> Settings:
    # A file database gives each thread its own connection, like Postgres in production.
    return Settings(
        _env_file=None,
        db_url=f"sqlite:///{tmp_path / 'test.db'}",
        auth_mode="oidc",
        oidc_issuer_url="https://issuer.test",
        oidc_audience=COMPONENT,
        necsora_catalog_source="local",
        necsora_catalog_local_path=str(tmp_path / "releases"),
        necsora_catalog_sync_on_start=False,
        necsora_catalog_sync_interval=0,
        necsora_catalog_webhook_secret="webhook-secret",
    )


@pytest.fixture
def issuer() -> LocalIssuer:
    return LocalIssuer(audience=COMPONENT)


@pytest.fixture
def app_factory(releases):
    def make(settings: Settings):
        return build_app(settings, LocalSource(releases))

    return make


@pytest.fixture
def client(settings, issuer, app_factory):
    app = app_factory(settings)
    issuer.install(app)
    with TestClient(app, raise_server_exceptions=False) as test_client:  # runs migrations
        app.state.indexer.sync()
        yield test_client


@pytest.fixture
def multi_tenant() -> bool:
    return MULTI_TENANT


@pytest.fixture
def auth(issuer):
    """auth(scopes...) -> headers with a valid bearer token."""

    def make(*scopes: str, tenant: str | None = None, subject: str = "agent-1"):
        return issuer.headers(subject, scopes=scopes, tenant=tenant)

    make.READ = READ
    make.ADMIN = ADMIN
    return make
