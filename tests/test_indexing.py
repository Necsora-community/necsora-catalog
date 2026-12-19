"""Indexing: validation gate, immutability, moved tags, sync triggers and events."""

import hashlib
import hmac
import json

import yaml
from sqlalchemy import select


def outbox_types(client):
    tables = client.app.state.bus.tables
    with client.app.state.engine.connect() as connection:
        return [
            row.type
            for row in connection.execute(select(tables.outbox).order_by(tables.outbox.c.id))
        ]


def test_first_sync_indexes_and_announces(client):
    types = outbox_types(client)
    assert types.count("com.necsora.necsora-catalog.version.indexed") == 6
    assert types.count("com.necsora.necsora-catalog.version.rejected") == 1


def test_second_sync_changes_nothing(client):
    report = client.app.state.indexer.sync()
    assert report.indexed == [] and report.rejected == [] and report.unchanged == 7
    assert report.skipped == ["website@1.0.0"]  # tagged, but not a component


def test_manifest_must_match_repository_and_tag(client, add_release, releases):
    manifest = yaml.safe_load((releases / "agent-runner" / "v0.1.0" / "component.yaml").read_text())
    manifest["metadata"]["version"] = "0.1.0"  # tag says 0.2.0
    folder = add_release("agent-runner", "v0.2.0", manifest)
    (folder / "api").mkdir()
    (folder / "api" / "openapi.yaml").write_text("openapi: 3.1.0\npaths: {}\n")
    client.app.state.indexer.sync("agent-runner")
    version = client.app.state.indexer.source.list_releases("agent-runner")
    assert [r.version for r in version] == ["0.1.0", "0.2.0"]
    from catalog import service

    with client.app.state.session_factory() as session:
        found = service.get_version(session, "agent-runner", "0.2.0")
        assert found.status == "rejected"
        assert found.errors == ["metadata.version '0.1.0' does not match the tag 'v0.2.0'"]


def test_a_moved_tag_is_reindexed(client, releases, auth):
    path = releases / "members" / "v0.1.0" / "component.yaml"
    manifest = yaml.safe_load(path.read_text())
    manifest["metadata"]["description"] = "Member registry, memberships, fees and renewals"
    path.write_text(yaml.safe_dump(manifest, sort_keys=False))
    report = client.app.state.indexer.sync("members")
    assert report.indexed == ["members@0.1.0"]
    body = client.get("/v1/components/members", headers=auth(auth.READ)).json()
    assert body["description"].endswith("fees and renewals")


def test_sync_endpoint_requires_admin(client, auth, add_release, releases):
    assert client.post("/v1/syncs", json={}, headers=auth(auth.READ)).status_code == 403
    source = releases / "identity" / "v0.2.0"
    manifest = yaml.safe_load((source / "component.yaml").read_text())
    manifest["metadata"]["version"] = "0.3.0"
    add_release(
        "identity",
        "v0.3.0",
        manifest,
        {
            str(p.relative_to(source)): p.read_text()
            for p in source.rglob("*")
            if p.is_file() and p.name != "component.yaml"
        },
    )
    response = client.post("/v1/syncs", json={"repository": "identity"}, headers=auth(auth.ADMIN))
    assert response.status_code == 202
    assert response.json() == {"status": "started", "repository": "identity"}
    latest = client.get("/v1/components/identity", headers=auth(auth.READ)).json()["latestVersion"]
    assert latest == "0.3.0"  # background task ran after the response


def sign(body: bytes, secret: str = "webhook-secret") -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_webhook_rejects_bad_signatures(client):
    body = json.dumps({"zen": "hi"}).encode()
    response = client.post(
        "/webhooks/github",
        content=body,
        headers={"X-GitHub-Event": "ping", "X-Hub-Signature-256": "sha256=deadbeef"},
    )
    assert response.status_code == 401


def test_webhook_ping_and_release(client, add_release, releases, auth):
    ping = json.dumps({"zen": "hi"}).encode()
    response = client.post(
        "/webhooks/github",
        content=ping,
        headers={"X-GitHub-Event": "ping", "X-Hub-Signature-256": sign(ping)},
    )
    assert response.json() == {"status": "pong"}

    source = releases / "members" / "v0.1.0"
    manifest = yaml.safe_load((source / "component.yaml").read_text())
    manifest["metadata"]["version"] = "0.1.1"
    add_release(
        "members",
        "v0.1.1",
        manifest,
        {"api/openapi.yaml": (source / "api/openapi.yaml").read_text()},
    )
    payload = json.dumps(
        {
            "action": "published",
            "release": {"tag_name": "v0.1.1"},
            "repository": {"name": "members"},
        }
    ).encode()
    response = client.post(
        "/webhooks/github",
        content=payload,
        headers={"X-GitHub-Event": "release", "X-Hub-Signature-256": sign(payload)},
    )
    assert response.status_code == 202
    assert response.json()["status"] == "indexing"
    body = client.get("/v1/components/members", headers=auth(auth.READ)).json()
    assert body["latestVersion"] == "0.1.1"


def test_webhook_is_not_part_of_the_api(client):
    assert "/webhooks/github" not in client.app.openapi()["paths"]


def test_webhook_disabled_without_secret(settings, issuer, app_factory):
    from fastapi.testclient import TestClient

    settings.necsora_catalog_webhook_secret = None
    app = app_factory(settings)
    with TestClient(app) as client:
        response = client.post(
            "/webhooks/github", content=b"{}", headers={"X-GitHub-Event": "ping"}
        )
    assert response.status_code == 503
