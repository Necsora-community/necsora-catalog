"""Property-based contract tests: Schemathesis generates requests from api/openapi.yaml and
checks that every response matches the contract (status codes, content types, schemas)
and that no request causes a server error."""

from pathlib import Path

import pytest
import schemathesis
from hypothesis import HealthCheck, settings

CONTRACT = Path(__file__).parent.parent / "api" / "openapi.yaml"


@pytest.fixture
def api_schema(settings, issuer, app_factory):
    settings.necsora_catalog_sync_on_start = True  # index the fixture releases when the app starts
    app = app_factory(settings)
    issuer.install(app)
    schema = schemathesis.openapi.from_path(CONTRACT)
    schema.app = app  # Schemathesis runs the app lifespan (migrations, event bus, MCP)
    return schema


schema = schemathesis.pytest.from_fixture("api_schema")


@schema.parametrize()
@settings(max_examples=30, deadline=None, suppress_health_check=list(HealthCheck))
def test_api_conforms_to_contract(case, auth):
    # Every request carries a valid token, so Schemathesis' "invalid request must be
    # rejected" check would misfire on cases it generated without one.
    case.call_and_validate(
        headers=auth(auth.READ, auth.ADMIN),
        excluded_checks=[schemathesis.checks.negative_data_rejection],
    )
