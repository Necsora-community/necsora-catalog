"""Composition: version resolution, application validation and drafting."""

import copy

import yaml


def resolve(client, auth, *components):
    return client.post(
        "/v1/resolutions", json={"components": list(components)}, headers=auth(auth.READ)
    )


def test_resolution_backtracks_to_a_compatible_set(client, auth):
    # notifications 0.2.0 needs identity ^0.2, members needs ^0.1: the answer is notifications 0.1.0
    body = resolve(client, auth, {"name": "members"}, {"name": "notifications"}).json()
    versions = {c["name"]: c["version"] for c in body["components"]}
    assert versions == {"identity": "0.1.0", "members": "0.1.0", "notifications": "0.1.0"}
    assert body["added"] == ["identity"]
    assert body["conflicts"] == []
    identity = next(c for c in body["components"] if c["name"] == "identity")
    assert sorted(identity["requestedBy"]) == ["members@0.1.0", "notifications@0.1.0"]


def test_resolution_reports_conflicts(client, auth):
    body = resolve(
        client, auth, {"name": "members"}, {"name": "notifications", "version": "^0.2"}
    ).json()
    (conflict,) = body["conflicts"]
    assert conflict["component"] == "identity"
    assert {c["range"] for c in conflict["constraints"]} == {"^0.1", "^0.2"}


def test_resolution_of_unknown_components(client, auth):
    body = resolve(client, auth, {"name": "nope"}).json()
    assert body["conflicts"][0]["reason"] == "unknown component or no valid version"


def test_invalid_ranges_are_rejected_with_422(client, auth):
    response = resolve(client, auth, {"name": "identity", "version": "newest please"})
    assert response.status_code == 422
    assert response.json()["errors"][0]["location"].startswith("body.components")


def test_draft_adds_dependencies_and_lists_todo(client, auth):
    response = client.post(
        "/v1/applications/drafts",
        json={
            "name": "association-manager",
            "components": [{"name": "members"}, {"name": "notifications"}],
            "providers": {"postgres": "supabase"},
        },
        headers=auth(auth.READ),
    )
    body = response.json()
    app = body["application"]
    assert response.status_code == 200
    assert [c["name"] for c in app["components"]] == ["identity", "members", "notifications"]
    assert {"name": "db", "type": "postgres", "provider": "supabase"} in app["resources"]
    assert body["added"] == ["identity"]
    assert any("IDENTITY_SIGNING_KEY" in item for item in body["todo"])
    assert yaml.safe_load(body["yaml"]) == app


def test_draft_adds_producers_of_required_events(client, auth, add_release):
    audit = {
        "apiVersion": "necsora.com/v0",
        "kind": "Component",
        "metadata": {
            "name": "audit",
            "version": "0.1.0",
            "description": "Audit trail of user lifecycle events",
            "license": "AGPL-3.0-only",
        },
        "consumes": {"events": [{"type": "com.necsora.identity.user.created", "required": True}]},
    }
    add_release("audit", "v0.1.0", audit)
    client.app.state.indexer.sync("audit")
    body = client.post(
        "/v1/applications/drafts",
        json={"components": [{"name": "audit"}]},
        headers=auth(auth.READ),
    ).json()
    assert body["added"] == ["identity"]


def draft(client, auth):
    return client.post(
        "/v1/applications/drafts",
        json={"components": [{"name": "members"}, {"name": "notifications"}]},
        headers=auth(auth.READ),
    ).json()["application"]


def validate(client, auth, application):
    return client.post(
        "/v1/applications/validations", json={"application": application}, headers=auth(auth.READ)
    ).json()


def test_validation_requires_filled_placeholders(client, auth):
    app = draft(client, auth)
    result = validate(client, auth, app)
    assert result["valid"] is False
    assert any("CHANGE_ME" in e for e in result["errors"])

    for entry in app["components"]:
        entry["config"] = {key: "https://example.org" for key in entry.get("config", {})}
        if not entry["config"]:
            del entry["config"]
    result = validate(client, auth, app)
    assert result == {
        "valid": True,
        "errors": [],
        "resolvedVersions": {"identity": "0.1.0", "members": "0.1.0", "notifications": "0.1.0"},
    }


def test_validation_reports_composition_errors(client, auth):
    app = draft(client, auth)
    broken = copy.deepcopy(app)
    broken["components"] = [c for c in broken["components"] if c["name"] != "identity"]
    errors = validate(client, auth, broken)["errors"]
    assert (
        "'members' requires component 'identity', which is missing from the application" in errors
    )
    assert any("consumes 'com.necsora.identity.user.created'" in e for e in errors)


def test_validation_of_a_non_manifest_returns_errors(client, auth):
    result = validate(client, auth, {"hello": "world"})
    assert result["valid"] is False and result["errors"][0].startswith("schema:")
