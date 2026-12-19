"""Where components run (test, production) and what the version running there costs."""

import hashlib

import pytest
import yaml
from fastapi.testclient import TestClient
from necsora_core import ConfigurationError

REPORT = "necsora-catalog:report"
COST = {"model": "usage", "unit": "request", "price": 0.002, "currency": "EUR", "freeQuota": 1000}


def url(name="identity", environment=None):
    base = f"/v1/components/{name}/deployments"
    return f"{base}/{environment}" if environment else base


def put(client, auth, environment="production", version="0.2.0", name="identity", **body):
    return client.put(
        url(name, environment),
        json={"version": version, **body},
        headers=auth(REPORT),
    )


def test_a_component_with_no_deployment_runs_nowhere(client, auth):
    response = client.get(url(), headers=auth(auth.READ))
    assert response.status_code == 200
    assert response.json() == {"component": "identity", "items": []}


def test_pipeline_reports_where_a_component_runs(client, auth):
    test = put(client, auth, "test", "0.1.0", url="https://identity.test.example.org")
    assert test.status_code == 200
    reported = put(client, auth, "production", "0.2.0", url="https://identity.example.org")
    assert reported.status_code == 200
    assert reported.json()["environment"] == "production"

    items = client.get(url(), headers=auth(auth.READ)).json()["items"]
    assert [(i["environment"], i["version"], i["upToDate"]) for i in items] == [
        ("test", "0.1.0", False),
        ("production", "0.2.0", True),
    ]
    assert items[1]["url"] == "https://identity.example.org"


def test_a_new_report_replaces_the_previous_version(client, auth):
    put(client, auth, "production", "0.1.0")
    put(client, auth, "production", "0.2.0")
    items = client.get(url(), headers=auth(auth.READ)).json()["items"]
    assert [(i["environment"], i["version"]) for i in items] == [("production", "0.2.0")]


def test_unknown_or_rejected_versions_cannot_be_deployed(client, auth):
    assert put(client, auth, version="9.9.9").status_code == 404
    assert put(client, auth, name="broken", version="1.0.0").status_code == 404
    assert put(client, auth, name="nonexistent").status_code == 404


def test_latest_is_not_an_exact_version(client, auth):
    assert put(client, auth, version="latest").status_code == 422


def test_only_test_and_production_exist(client, auth):
    assert put(client, auth, "staging").status_code == 422


def test_reporting_needs_the_report_scope(client, auth):
    body = {"version": "0.2.0"}
    assert client.put(url(environment="test"), json=body).status_code == 401
    for scope in (auth.READ, auth.ADMIN):
        denied = client.put(url(environment="test"), json=body, headers=auth(scope))
        assert denied.status_code == 403
    assert client.get(url(), headers=auth(REPORT)).status_code == 403


def test_a_retired_deployment_can_be_removed(client, auth):
    put(client, auth, "test", "0.1.0")
    assert client.delete(url(environment="test"), headers=auth(REPORT)).status_code == 204
    assert client.get(url(), headers=auth(auth.READ)).json()["items"] == []
    assert client.delete(url(environment="test"), headers=auth(REPORT)).status_code == 404


def release_with_cost(releases, add_release, version, cost):
    """Publishes a new identity release whose manifest declares a cost policy."""
    source = releases / "identity" / "v0.2.0"
    manifest = yaml.safe_load((source / "component.yaml").read_text())
    manifest["metadata"]["version"] = version
    manifest["cost"] = cost
    files = {
        str(path.relative_to(source)): path.read_text()
        for path in source.rglob("*")
        if path.is_file() and path.name != "component.yaml"
    }
    add_release("identity", f"v{version}", manifest, files)


def test_cost_policy_is_that_of_the_deployed_version(client, auth, releases, add_release):
    release_with_cost(releases, add_release, "0.3.0", {**COST, "price": 0.001})
    release_with_cost(releases, add_release, "0.4.0", COST)
    assert client.app.state.indexer.sync().rejected == []
    put(client, auth, "test", "0.3.0")
    put(client, auth, "production", "0.4.0")
    put(client, auth, "production", "0.2.0", name="notifications")  # declares no cost

    items = client.get(url(), headers=auth(auth.READ)).json()["items"]
    assert [i["cost"]["price"] for i in items] == [0.001, 0.002]


def test_a_malformed_cost_policy_rejects_the_release(client, releases, add_release):
    release_with_cost(releases, add_release, "0.3.0", {"model": "usage", "price": 1})
    assert client.app.state.indexer.sync().rejected == ["identity@0.3.0"]


def test_component_detail_shows_the_cost_policy_of_the_latest_version(
    client, auth, releases, add_release
):
    assert client.get("/v1/components/identity", headers=auth(auth.READ)).json()["cost"] is None
    release_with_cost(releases, add_release, "0.3.0", COST)
    client.app.state.indexer.sync()
    detail = client.get("/v1/components/identity", headers=auth(auth.READ)).json()
    assert detail["cost"] == COST


@pytest.mark.parametrize("name", ["identity", "notifications"])
def test_deployments_of_different_components_are_independent(client, auth, name):
    put(client, auth, "production", "0.1.0", name=name)
    others = {"identity", "notifications"} - {name}
    for other in others:
        assert client.get(url(other), headers=auth(auth.READ)).json()["items"] == []


# ------------------------------------------------------------------ report key (pipelines)

KEY = "k" * 64
OTHER_KEY = "o" * 64


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.fixture
def keyed(settings, issuer, app_factory):
    """A catalog accepting two report keys (the second one is the rotation successor)."""
    configured = settings.model_copy(
        update={"necsora_catalog_report_key_sha256": f"{sha256(KEY)}, {sha256(OTHER_KEY).upper()}"}
    )
    app = app_factory(configured)
    issuer.install(app)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        app.state.indexer.sync()
        yield test_client


def bearer(key):
    return {"Authorization": f"Bearer {key}"}


def report(client, headers):
    return client.put(url(environment="test"), json={"version": "0.2.0"}, headers=headers)


def test_a_pipeline_reports_and_removes_with_its_key(keyed):
    for key in (KEY, OTHER_KEY):
        reported = keyed.put(
            url(environment="test"), json={"version": "0.2.0"}, headers=bearer(key)
        )
        assert reported.status_code == 200
        assert keyed.delete(url(environment="test"), headers=bearer(key)).status_code == 204


def test_a_wrong_key_is_rejected(keyed):
    for key in ("x" * 64, KEY[:-1], sha256(KEY), ""):
        assert report(keyed, bearer(key)).status_code == 401, key
    assert report(keyed, {}).status_code == 401


def test_the_key_opens_nothing_but_the_deployment_endpoints(keyed):
    assert keyed.get(url(), headers=bearer(KEY)).status_code == 401
    assert keyed.get("/v1/components", headers=bearer(KEY)).status_code == 401
    assert keyed.post("/v1/syncs", json={}, headers=bearer(KEY)).status_code == 401


def test_oidc_tokens_still_work_next_to_keys(keyed, auth):
    assert (
        keyed.put(
            url(environment="test"), json={"version": "0.2.0"}, headers=auth(REPORT)
        ).status_code
        == 200
    )
    denied = keyed.put(url(environment="test"), json={"version": "0.2.0"}, headers=auth(auth.READ))
    assert denied.status_code == 403


def test_without_configured_keys_a_key_is_just_an_invalid_token(client):
    assert report(client, bearer(KEY)).status_code == 401


@pytest.mark.parametrize("value", [KEY, "abc", sha256(KEY)[:-1], f"{sha256(KEY)},zz"])
def test_the_configuration_takes_hashes_not_keys(settings, value):
    configured = settings.model_copy(update={"necsora_catalog_report_key_sha256": value})
    with pytest.raises(ConfigurationError, match="SHA-256"):
        configured.check_report_keys()
