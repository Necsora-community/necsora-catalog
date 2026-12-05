"""The OpenAPI contract in api/openapi.yaml is the source of truth.

These tests fail when the implementation and the contract diverge: every operation in the
contract must be implemented (same method, path and operationId) and vice versa.
"""

import re
from pathlib import Path

import yaml

CONTRACT = Path(__file__).parent.parent / "api" / "openapi.yaml"
METHODS = {"get", "post", "put", "patch", "delete"}
VERSIONED = re.compile(r"^/v\d+/")


def operations(spec: dict) -> dict[tuple[str, str], dict]:
    """Operations under versioned paths (/v1/...), keyed by (METHOD, path)."""
    return {
        (method.upper(), path): operation
        for path, item in spec["paths"].items()
        if VERSIONED.match(path)
        for method, operation in item.items()
        if method in METHODS
    }


def test_contract_and_implementation_have_the_same_operations(client):
    contract = operations(yaml.safe_load(CONTRACT.read_text(encoding="utf-8")))
    implemented = operations(client.app.openapi())
    assert sorted(contract) == sorted(implemented)


def test_operation_ids_match(client):
    contract = operations(yaml.safe_load(CONTRACT.read_text(encoding="utf-8")))
    implemented = operations(client.app.openapi())
    for key, operation in contract.items():
        assert operation["operationId"] == implemented[key]["operationId"], key


def test_success_status_codes_match(client):
    contract = operations(yaml.safe_load(CONTRACT.read_text(encoding="utf-8")))
    implemented = operations(client.app.openapi())
    for key, operation in contract.items():
        contract_ok = {code for code in operation["responses"] if code.startswith("2")}
        implemented_ok = {code for code in implemented[key]["responses"] if code.startswith("2")}
        assert contract_ok == implemented_ok, key
