"""Catalog events match their declared schemas."""

import json
import time
from pathlib import Path

import jsonschema

EVENTS_DIR = Path(__file__).parent.parent / "events"


def published(client):
    return [json.loads(payload) for _, payload in client.app.state.bus.broker.published]


def test_indexing_events_are_relayed_and_match_their_schemas(client):
    deadline = time.time() + 5
    while len(published(client)) < 7 and time.time() < deadline:
        time.sleep(0.05)
    events = published(client)
    assert len(events) == 7
    for event in events:
        name = event["type"].split(".", 3)[3]  # version.indexed / version.rejected
        schema = json.loads((EVENTS_DIR / f"{name}.json").read_text(encoding="utf-8"))
        jsonschema.validate(event["data"], schema)
        assert event["source"] == "/necsora-catalog" and "tenantid" not in event
    rejected = [e for e in events if e["type"].endswith("rejected")]
    assert rejected[0]["subject"] == "broken@1.0.0"
