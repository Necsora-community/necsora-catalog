import pytest


def test_create_get_list_delete(client, auth):
    headers = auth(auth.READ, auth.WRITE)

    created = client.post("/v1/items", json={"name": "First"}, headers=headers)
    assert created.status_code == 201
    item = created.json()
    assert set(item) == {"id", "name", "createdAt"}
    assert item["createdAt"].endswith("Z") or item["createdAt"].endswith("+00:00")

    assert client.get(f"/v1/items/{item['id']}", headers=headers).json() == item
    assert client.get("/v1/items", headers=headers).json() == {"items": [item], "nextCursor": None}

    assert client.delete(f"/v1/items/{item['id']}", headers=headers).status_code == 204
    assert client.get(f"/v1/items/{item['id']}", headers=headers).status_code == 404


def test_cursor_pagination(client, auth):
    headers = auth(auth.READ, auth.WRITE)
    ids = [
        client.post("/v1/items", json={"name": f"n{i}"}, headers=headers).json()["id"]
        for i in range(5)
    ]

    seen, cursor = [], None
    while True:
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = client.get("/v1/items", params=params, headers=headers).json()
        seen += [item["id"] for item in page["items"]]
        cursor = page["nextCursor"]
        if cursor is None:
            break
    assert seen == ids


def test_requires_token(client):
    response = client.get("/v1/items")
    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"


def test_requires_scope(client, auth):
    response = client.post("/v1/items", json={"name": "x"}, headers=auth(auth.READ))
    assert response.status_code == 403
    assert response.json()["requiredScopes"] == [auth.WRITE]


def test_not_found_is_problem(client, auth):
    response = client.get("/v1/items/01ARZ3NDEKTSV4RRFFQ69G5FAV", headers=auth(auth.READ))
    assert response.status_code == 404
    assert response.json()["type"] == "https://necsora.com/problems/not-found"


def test_validation_error_is_problem(client, auth):
    response = client.post("/v1/items", json={"name": ""}, headers=auth(auth.WRITE))
    assert response.status_code == 422
    assert response.json()["errors"][0]["location"] == "body.name"


def test_tenants_are_isolated(client, auth, multi_tenant):
    if not multi_tenant:
        pytest.skip("single-tenant component")
    tenant_a = auth(auth.READ, auth.WRITE, tenant="tenant-a")
    tenant_b = auth(auth.READ, auth.WRITE, tenant="tenant-b")

    item = client.post("/v1/items", json={"name": "Private"}, headers=tenant_a).json()

    assert client.get(f"/v1/items/{item['id']}", headers=tenant_b).status_code == 404
    assert client.get("/v1/items", headers=tenant_b).json()["items"] == []
    assert client.delete(f"/v1/items/{item['id']}", headers=tenant_b).status_code == 404


def test_token_without_tenant_is_rejected(client, issuer, auth, multi_tenant):
    if not multi_tenant:
        pytest.skip("single-tenant component")
    headers = issuer.headers(scopes=[auth.READ], tenant=None)
    assert client.get("/v1/items", headers=headers).status_code == 403
