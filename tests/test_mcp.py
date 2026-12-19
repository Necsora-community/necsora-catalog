"""The catalog through MCP, as the AI factory uses it."""

import asyncio
import socket
import threading
import time

import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


@pytest.fixture
def server(settings, issuer, app_factory):
    app = app_factory(settings)
    issuer.install(app)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    uv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=uv.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not uv.started and time.time() < deadline:
        time.sleep(0.05)
    app.state.indexer.sync()
    yield f"http://127.0.0.1:{port}/mcp"
    uv.should_exit = True
    thread.join(5)


def with_mcp(url, headers, scenario):
    async def main():
        async with (
            httpx2.AsyncClient(headers=headers) as http,
            Client(streamable_http_client(url, http_client=http)) as client,
        ):
            return await scenario(client)

    return asyncio.run(main())


def test_fourteen_tools_with_correct_hints(server, auth):
    async def scenario(client):
        return {tool.name: tool for tool in (await client.list_tools()).tools}

    tools = with_mcp(server, auth(auth.READ), scenario)
    assert set(tools) == {
        "searchComponents",
        "getComponent",
        "listComponentVersions",
        "getManifest",
        "getContract",
        "findEventProducers",
        "findEventConsumers",
        "getDeployments",
        "reportDeployment",
        "removeDeployment",
        "resolveComponents",
        "validateApplication",
        "draftApplication",
        "syncCatalog",
    }
    for name in (
        "resolveComponents",
        "validateApplication",
        "draftApplication",
        "searchComponents",
    ):
        assert tools[name].annotations.read_only_hint is True, name
    assert tools["syncCatalog"].annotations.read_only_hint is False


def test_agent_composes_an_application(server, auth):
    """The example of the design document: discover, connect through events, draft, validate."""

    async def scenario(client):
        found = await client.call_tool("searchComponents", {"q": "members"})
        members = await client.call_tool("getManifest", {"name": "members", "version": "latest"})
        required = [
            e["type"]
            for e in members.structured_content["manifest"]["consumes"]["events"]
            if e.get("required")
        ]
        producers = await client.call_tool("findEventProducers", {"event_type": required[0]})
        draft = await client.call_tool(
            "draftApplication",
            {
                "body": {
                    "name": "association-manager",
                    "components": [{"name": "members"}, {"name": "notifications"}],
                }
            },
        )
        application = draft.structured_content["application"]
        for entry in application["components"]:
            if "config" in entry:
                entry["config"] = {k: "https://example.org" for k in entry["config"]}
        validation = await client.call_tool(
            "validateApplication", {"body": {"application": application}}
        )
        return found, producers, draft, validation

    found, producers, draft, validation = with_mcp(server, auth(auth.READ), scenario)
    assert [i["name"] for i in found.structured_content["items"]] == ["members"]
    assert producers.structured_content["items"][0]["component"] == "identity"
    assert draft.structured_content["added"] == ["identity"]
    assert validation.structured_content["valid"] is True, validation.structured_content


def test_agents_cannot_sync(server, auth):
    async def scenario(client):
        return await client.call_tool("syncCatalog", {"body": {}})

    result = with_mcp(server, auth(auth.READ), scenario)
    assert result.is_error and result.structured_content["status"] == 403


def test_agent_asks_where_a_component_runs(server, auth):
    """\"Where does identity run?\": the pipeline reports, the agent reads."""
    import httpx

    base = server.removesuffix("/mcp")
    reported = httpx.put(
        f"{base}/v1/components/identity/deployments/production",
        json={"version": "0.2.0", "url": "https://identity.example.org"},
        headers=auth("necsora-catalog:report"),
    )
    assert reported.status_code == 200

    async def scenario(client):
        return await client.call_tool("getDeployments", {"name": "identity"})

    result = with_mcp(server, auth(auth.READ), scenario)
    assert result.structured_content["items"][0]["environment"] == "production"
    assert result.structured_content["items"][0]["url"] == "https://identity.example.org"


def test_agents_cannot_report_deployments(server, auth):
    async def scenario(client):
        return await client.call_tool(
            "reportDeployment",
            {"name": "identity", "environment": "test", "body": {"version": "0.2.0"}},
        )

    result = with_mcp(server, auth(auth.READ), scenario)
    assert result.is_error and result.structured_content["status"] == 403
