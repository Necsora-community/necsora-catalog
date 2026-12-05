"""Discovery: search, describe, versions, manifests, contracts, events."""


def names(response):
    return [item["name"] for item in response.json()["items"]]


def test_search_lists_components_with_a_valid_version(client, auth):
    response = client.get("/v1/components", headers=auth(auth.READ))
    assert response.status_code == 200
    assert names(response) == ["agent-runner", "identity", "members", "notifications"]


def test_search_can_include_rejected_components(client, auth):
    response = client.get("/v1/components?includeRejected=true", headers=auth(auth.READ))
    assert "broken" in names(response)


def test_search_by_text_tag_and_event(client, auth):
    headers = auth(auth.READ)
    assert names(client.get("/v1/components?q=email", headers=headers)) == ["notifications"]
    assert names(client.get("/v1/components?tag=oidc", headers=headers)) == ["identity"]
    by_event = client.get(
        "/v1/components?providesEvent=com.necsora.identity.user.created", headers=headers
    )
    assert names(by_event) == ["identity"]


def test_search_paginates_by_name(client, auth):
    headers = auth(auth.READ)
    first = client.get("/v1/components?limit=3", headers=headers).json()
    assert [i["name"] for i in first["items"]] == ["agent-runner", "identity", "members"]
    second = client.get(f"/v1/components?limit=3&cursor={first['nextCursor']}", headers=headers)
    assert names(second) == ["notifications"]
    assert second.json()["nextCursor"] is None


def test_component_detail_follows_the_latest_valid_version(client, auth):
    body = client.get("/v1/components/identity", headers=auth(auth.READ)).json()
    assert body["latestVersion"] == "0.2.0"
    assert body["description"].endswith("with OIDC and SSO")
    assert "listOrganizations" in [op["operationId"] for op in body["operations"]]
    assert {"type": "com.necsora.identity.user.created", "required": None} in body["providedEvents"]
    assert body["mcp"] is True
    assert body["agentSummary"].startswith("Use this component when")


def test_unknown_component_is_404_problem(client, auth):
    response = client.get("/v1/components/nope", headers=auth(auth.READ))
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"


def test_versions_include_rejected_ones_with_errors(client, auth):
    body = client.get("/v1/components/broken/versions", headers=auth(auth.READ)).json()
    (version,) = body["items"]
    assert version["status"] == "rejected"
    assert any("must start with 'com.necsora.broken.'" in e for e in version["errors"])
    newest_first = client.get("/v1/components/identity/versions", headers=auth(auth.READ)).json()
    assert [v["version"] for v in newest_first["items"]] == ["0.2.0", "0.1.0"]


def test_manifest_latest_and_exact(client, auth):
    headers = auth(auth.READ)
    latest = client.get("/v1/components/identity/versions/latest/manifest", headers=headers).json()
    exact = client.get("/v1/components/identity/versions/0.1.0/manifest", headers=headers).json()
    assert latest["version"] == "0.2.0" and exact["version"] == "0.1.0"
    assert exact["manifest"]["metadata"]["name"] == "identity"
    missing = client.get("/v1/components/identity/versions/9.9.9/manifest", headers=headers)
    assert missing.status_code == 404


def test_contracts_are_served_from_the_snapshot(client, auth):
    headers = auth(auth.READ)
    base = "/v1/components/identity/versions/0.2.0/contracts"
    openapi = client.get(f"{base}/openapi", headers=headers).json()
    assert "listOrganizations" in openapi["content"] and len(openapi["sha256"]) == 64
    assert client.get(f"{base}/asyncapi", headers=headers).json()["path"] == "events/asyncapi.yaml"
    event = client.get(
        f"{base}/event?type=com.necsora.identity.user.created", headers=headers
    ).json()
    assert event["eventType"] == "com.necsora.identity.user.created"
    assert event["path"] == "events/user.created.json"
    missing = client.get(
        "/v1/components/notifications/versions/latest/contracts/asyncapi", headers=headers
    )
    assert missing.status_code == 404


def test_event_producers_and_consumers(client, auth):
    headers = auth(auth.READ)
    event = "com.necsora.identity.user.created"
    producers = client.get(f"/v1/events/{event}/producers", headers=headers).json()
    consumers = client.get(f"/v1/events/{event}/consumers", headers=headers).json()
    assert producers["items"] == [{"component": "identity", "version": "0.2.0", "required": None}]
    assert {"component": "members", "version": "0.1.0", "required": True} in consumers["items"]
    assert {"component": "notifications", "version": "0.2.0", "required": False} in consumers[
        "items"
    ]


def test_reading_requires_the_read_scope(client, auth):
    assert client.get("/v1/components").status_code == 401
    response = client.get("/v1/components", headers=auth("other:read"))
    assert response.status_code == 403
    assert response.json()["requiredScopes"] == [auth.READ]
