"""GitHub webhook: index a repository as soon as a release or a tag is published.

The endpoint lives outside /v1, so it is neither part of the public contract nor an MCP tool.
Requests are accepted only when signed with the shared secret (X-Hub-Signature-256)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse
from necsora_conventions import normalize_tag
from necsora_core import Problem, Unauthorized

logger = logging.getLogger(__name__)

router = APIRouter()


def signature_is_valid(secret: str, body: bytes, header: str | None) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


@router.post("/webhooks/github", include_in_schema=False, status_code=202)
async def github_webhook(request: Request, background: BackgroundTasks) -> JSONResponse:
    secret = request.app.state.settings.necsora_catalog_webhook_secret
    if not secret:
        raise Problem(
            503, "webhook-disabled", "Webhook disabled", "NECSORA_CATALOG_WEBHOOK_SECRET is not set"
        )
    body = await request.body()
    if not signature_is_valid(secret, body, request.headers.get("x-hub-signature-256")):
        raise Unauthorized("Invalid webhook signature")

    event = request.headers.get("x-github-event", "")
    try:
        payload = json.loads(body or b"{}")
    except json.JSONDecodeError:
        payload = {}
    repository = (payload.get("repository") or {}).get("name")

    tag = None
    if event == "release" and payload.get("action") in ("published", "released", "edited"):
        tag = (payload.get("release") or {}).get("tag_name")
    elif event == "create" and payload.get("ref_type") == "tag":
        tag = payload.get("ref")
    elif event == "ping":
        return JSONResponse({"status": "pong"}, status_code=200)

    if not repository or not tag or normalize_tag(tag) is None:
        return JSONResponse({"status": "ignored"}, status_code=202)

    background.add_task(request.app.state.indexer.sync, repository)
    logger.info("Webhook accepted", extra={"repository": repository, "tag": tag, "event": event})
    return JSONResponse(
        {"status": "indexing", "repository": repository, "tag": tag}, status_code=202
    )
