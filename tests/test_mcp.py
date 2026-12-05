"""The MCP server exposes the API operations as tools, with the same auth and errors."""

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


def test_tools_match_api_operations(server, auth):
    async def scenario(client):
        return {tool.name: tool for tool in (await client.list_tools()).tools}

    tools = with_mcp(server, auth(auth.READ), scenario)
    assert set(tools) == {"listItems", "createItem", "getItem", "deleteItem"}
    assert tools["listItems"].annotations.read_only_hint is True
    assert tools["deleteItem"].annotations.destructive_hint is True


def test_agent_creates_and_reads_items(server, auth):
    headers = auth(auth.READ, auth.WRITE, subject="agent-1")

    async def scenario(client):
        created = await client.call_tool("createItem", {"body": {"name": "From an agent"}})
        listed = await client.call_tool("listItems", {"limit": 10})
        return created, listed

    created, listed = with_mcp(server, headers, scenario)
    assert created.is_error is False
    assert created.structured_content["name"] == "From an agent"
    assert [i["id"] for i in listed.structured_content["items"]] == [
        created.structured_content["id"]
    ]


def test_agent_without_write_scope_gets_problem(server, auth):
    async def scenario(client):
        return await client.call_tool("createItem", {"body": {"name": "x"}})

    result = with_mcp(server, auth(auth.READ), scenario)
    assert result.is_error is True
    assert result.structured_content["status"] == 403


def test_mcp_requires_token(server):
    response = httpx2.post(
        server,
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"Accept": "application/json, text/event-stream"},
    )
    assert response.status_code == 401
