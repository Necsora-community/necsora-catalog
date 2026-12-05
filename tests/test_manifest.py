"""Quick checks that component.yaml stays consistent with the code.
Full validation against the conventions schema runs in CI."""

from pathlib import Path

import yaml

from catalog import COMPONENT, MULTI_TENANT

ROOT = Path(__file__).parent.parent
MANIFEST = yaml.safe_load((ROOT / "component.yaml").read_text(encoding="utf-8"))


def test_name_matches_package():
    assert MANIFEST["metadata"]["name"] == COMPONENT


def test_tenancy_matches_code():
    assert MANIFEST["security"]["tenancy"] == ("multi" if MULTI_TENANT else "single")


def test_referenced_files_exist():
    provides = MANIFEST.get("provides", {})
    refs = [provides["api"]["openapi"]] if "api" in provides else []
    refs += [event["schema"] for event in provides.get("events", []) if "schema" in event]
    for ref in refs:
        assert (ROOT / ref).exists(), ref


def test_config_variables_are_prefixed():
    prefix = COMPONENT.upper().replace("-", "_") + "_"
    for variable in MANIFEST.get("config", []):
        assert variable["name"].startswith(prefix), variable["name"]


def test_events_and_scopes_are_namespaced():
    for event in MANIFEST.get("provides", {}).get("events", []):
        assert event["type"].startswith(f"com.necsora.{COMPONENT}."), event["type"]
    for scope in MANIFEST.get("security", {}).get("scopes", []):
        assert scope.startswith(f"{COMPONENT}:"), scope
