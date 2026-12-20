"""Catalog REST API. Every operation is also an MCP tool with the same name (operationId)."""

from __future__ import annotations

import hashlib
import hmac
import logging
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Path, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from necsora_conventions import is_valid_range
from necsora_core import Forbidden, NotFound, Principal, context, get_principal, require_scopes
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel
from sqlalchemy.orm import Session

from .. import COMPONENT, service
from ..db import get_session
from ..models import Component, ComponentVersion

logger = logging.getLogger(__name__)

router = APIRouter()

CanRead = Annotated[Principal, Depends(require_scopes(f"{COMPONENT}:read"))]
CanAdmin = Annotated[Principal, Depends(require_scopes(f"{COMPONENT}:admin"))]
REPORT_SCOPE = f"{COMPONENT}:report"
_bearer = HTTPBearer(auto_error=False, description="OIDC access token or report key")


async def report_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    """Deploy pipelines: a report key (only its SHA-256 is configured), or an OIDC token with
    scope necsora-catalog:report. The key opens the deployment endpoints and nothing else."""
    hashes: tuple[str, ...] = request.app.state.report_key_hashes
    if hashes and credentials is not None and credentials.scheme.lower() == "bearer":
        digest = hashlib.sha256(credentials.credentials.encode()).hexdigest()
        if any(hmac.compare_digest(digest, known) for known in hashes):
            principal = Principal(
                subject=f"report-key:{digest[:8]}",
                customer_id="default",
                scopes=frozenset({REPORT_SCOPE}),
            )
            context.customer_id.set(principal.customer_id)
            request.state.principal = principal
            return principal
    principal = await get_principal(request, credentials)
    if not principal.has_scopes([REPORT_SCOPE]):
        raise Forbidden("Missing required scopes", requiredScopes=[REPORT_SCOPE])
    return principal


CanReport = Annotated[Principal, Depends(report_principal)]
SessionDep = Annotated[Session, Depends(get_session)]

NAME = r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$"
VERSION = (
    r"^(latest|(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?)$"
)
EVENT_TYPE = r"^com\.necsora\.[a-z][a-z0-9-]*\.[a-z][a-z0-9-]*\.[a-z][a-z0-9-]*(\.v[0-9]+)?$"
READ_ONLY = {"x-necsora-read-only": True}
_CLAUSE = r"(\^|~|>=|<=|>|<|=)?(0|[1-9]\d*)(\.(0|[1-9]\d*)){0,2}(-[0-9A-Za-z.-]+)?"
RANGE = rf"^(|latest|{_CLAUSE}( {_CLAUSE})*)$"

Environment = Annotated[Literal["test", "production"], Path(description="Where the component runs")]
ComponentName = Annotated[str, Path(pattern=NAME, max_length=40, description="Component name")]
VersionParam = Annotated[
    str, Path(pattern=VERSION, max_length=64, description="Exact version, or `latest`")
]
EventTypeParam = Annotated[
    str, Path(pattern=EVENT_TYPE, max_length=200, description="CloudEvents type")
]


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


# ---------------------------------------------------------------------- models


class ComponentSummary(CamelModel):
    name: str
    description: str | None = None
    latest_version: str | None = None
    maturity: str | None = None
    tags: list[str] = []
    repository: str


class ComponentPage(CamelModel):
    items: list[ComponentSummary]
    next_cursor: str | None = None


class OperationInfo(CamelModel):
    operation_id: str
    method: str
    path: str
    summary: str | None = None


class EventRef(CamelModel):
    type: str
    required: bool | None = None


class ComponentDetail(ComponentSummary):
    agent_summary: str | None = None
    agent_examples: list[str] = []
    provided_events: list[EventRef] = []
    consumed_events: list[EventRef] = []
    operations: list[OperationInfo] = []
    required_components: list[dict[str, str]] = []
    required_resources: list[dict[str, str]] = []
    mcp: bool = False
    cost: dict[str, Any] | None = Field(
        default=None, description="Cost policy of the latest version, as its author declared it"
    )


class DeploymentInfo(CamelModel):
    environment: Literal["test", "production"]
    version: str
    url: str | None = None
    up_to_date: bool = Field(description="True when this is the latest valid version")
    cost: dict[str, Any] | None = Field(
        default=None, description="Cost policy of the deployed version, if it declares one"
    )
    reported_at: datetime


class DeploymentList(CamelModel):
    component: str
    items: list[DeploymentInfo]


class DeploymentReport(CamelModel):
    version: str = Field(pattern=VERSION, max_length=64, description="Exact version")
    url: str | None = Field(default=None, max_length=300, description="Where it is reachable")

    @field_validator("version")
    @classmethod
    def _exact(cls, value: str) -> str:
        if value == "latest":
            raise ValueError("must be an exact version, not latest")
        return value


class VersionInfo(CamelModel):
    version: str
    tag: str
    commit: str
    status: Literal["valid", "rejected"]
    indexed_at: datetime
    errors: list[str] = []


class VersionList(CamelModel):
    component: str
    items: list[VersionInfo]


class ManifestResponse(CamelModel):
    component: str
    version: str
    status: Literal["valid", "rejected"]
    manifest: dict[str, Any] | None = None


class ContractResponse(CamelModel):
    component: str
    version: str
    kind: Literal["openapi", "asyncapi", "event"]
    event_type: str | None = None
    path: str
    sha256: str
    content: str


class Participant(CamelModel):
    component: str
    version: str
    required: bool | None = None


class EventParticipants(CamelModel):
    event_type: str
    items: list[Participant]


class ComponentRequest(CamelModel):
    name: str = Field(pattern=NAME, max_length=40)
    version: str | None = Field(
        default=None,
        max_length=100,
        pattern=RANGE,
        description="Version range, e.g. ^0.2, ~0.3.1 or >=1.0.0 <2.0.0; empty or latest = newest",
    )

    @field_validator("version")
    @classmethod
    def _range(cls, value: str | None) -> str | None:
        if value not in (None, "", "latest") and not is_valid_range(value):
            raise ValueError("must be a version range such as ^1.2, ~0.3.1 or >=1.0.0 <2.0.0")
        return value


class ResolutionRequest(CamelModel):
    components: list[ComponentRequest] = Field(min_length=1, max_length=50)


class Constraint(CamelModel):
    range: str
    required_by: str


class Conflict(CamelModel):
    component: str
    constraints: list[Constraint]
    reason: str


class ResolvedComponent(CamelModel):
    name: str
    version: str
    requested_by: list[str]


class ResolutionResponse(CamelModel):
    components: list[ResolvedComponent]
    added: list[str]
    conflicts: list[Conflict]


class ValidationRequest(CamelModel):
    application: dict[str, Any] = Field(description="An application.yaml document, as JSON")


class ValidationResponse(CamelModel):
    valid: bool
    errors: list[str]
    resolved_versions: dict[str, str]


class DraftRequest(CamelModel):
    name: str = Field(default="new-application", pattern=NAME, max_length=40)
    description: str = Field(
        default="Application composed from the Necsora catalog", max_length=300
    )
    components: list[ComponentRequest] = Field(min_length=1, max_length=50)
    providers: dict[str, str] = Field(
        default_factory=dict,
        description='Resource provider by resource type, e.g. {"postgres": "supabase"}',
    )
    add_event_producers: bool = Field(
        default=True, description="Add components that publish events required by others"
    )


class DraftResponse(CamelModel):
    application: dict[str, Any]
    yaml: str
    added: list[str]
    todo: list[str]
    conflicts: list[Conflict]


class SyncRequest(CamelModel):
    repository: str | None = Field(default=None, pattern=NAME, max_length=100)


class SyncAccepted(CamelModel):
    status: Literal["started"]
    repository: str | None = None


# ---------------------------------------------------------------------- helpers


def _summary(component: Component) -> ComponentSummary:
    return ComponentSummary.model_validate(component)


def _detail(session: Session, component: Component) -> ComponentDetail:
    base = _summary(component).model_dump()
    if component.latest_version is None:
        return ComponentDetail(**base)
    latest = service.get_version(session, component.name, "latest")
    manifest = latest.manifest or {}
    provides, consumes = manifest.get("provides", {}), manifest.get("consumes", {})
    requires = manifest.get("requires", {})
    return ComponentDetail(
        **base,
        agent_summary=component.agent_summary,
        agent_examples=manifest.get("agent", {}).get("examples", []),
        provided_events=[EventRef(type=e["type"]) for e in provides.get("events", [])],
        consumed_events=[
            EventRef(type=e["type"], required=bool(e.get("required", False)))
            for e in consumes.get("events", [])
        ],
        operations=[OperationInfo.model_validate(op) for op in latest.operations],
        required_components=[
            {"name": c["name"], "version": c["version"]} for c in requires.get("components", [])
        ],
        required_resources=[
            {"name": r["name"], "type": r["type"]} for r in requires.get("resources", [])
        ],
        mcp=bool(provides.get("mcp", {}).get("enabled", False)),
        cost=manifest.get("cost"),
    )


def _not_found(exc: service.NotFoundError) -> NotFound:
    return NotFound(str(exc))


# ---------------------------------------------------------------------- reads


@router.get(
    "/components",
    response_model=ComponentPage,
    operation_id="searchComponents",
    summary="Search components",
    description="Components matching free text (name, description, agent summary), a tag, a "
    "maturity or a provided event type. Components with no valid version are hidden unless "
    "`includeRejected` is true. Sorted by name, cursor-paginated.",
)
def search_components(
    principal: CanRead,
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=100, description="Free text")] = None,
    tag: Annotated[str | None, Query(max_length=50)] = None,
    maturity: Annotated[
        Literal["experimental", "beta", "stable", "deprecated"] | None, Query()
    ] = None,
    provides_event: Annotated[
        str | None, Query(alias="providesEvent", max_length=200, description="CloudEvents type")
    ] = None,
    include_rejected: Annotated[bool, Query(alias="includeRejected")] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=40)] = None,
) -> ComponentPage:
    rows, next_cursor = service.search_components(
        session,
        query=q,
        tag=tag,
        maturity=maturity,
        provides_event=provides_event,
        include_rejected=include_rejected,
        limit=limit,
        cursor=cursor,
    )
    return ComponentPage(items=[_summary(c) for c in rows], next_cursor=next_cursor)


@router.get(
    "/components/{name}",
    response_model=ComponentDetail,
    operation_id="getComponent",
    summary="Describe a component",
    description="What the latest valid version does and does not do (agent summary), its "
    "operations, provided and consumed events, and what it requires.",
)
def get_component(name: ComponentName, principal: CanRead, session: SessionDep) -> ComponentDetail:
    try:
        return _detail(session, service.get_component(session, name))
    except service.NotFoundError as exc:
        raise _not_found(exc) from exc


@router.get(
    "/components/{name}/versions",
    response_model=VersionList,
    operation_id="listComponentVersions",
    summary="List the versions of a component",
    description="Every indexed version, newest first, with its status and validation errors.",
)
def list_component_versions(
    name: ComponentName, principal: CanRead, session: SessionDep
) -> VersionList:
    try:
        versions = service.list_versions(session, name)
    except service.NotFoundError as exc:
        raise _not_found(exc) from exc
    return VersionList(component=name, items=[VersionInfo.model_validate(v) for v in versions])


@router.get(
    "/components/{name}/deployments",
    response_model=DeploymentList,
    operation_id="getDeployments",
    summary="Where a component runs",
    description="The environments (test, production) where the component is deployed, with the "
    "version running in each, its URL, whether it is the latest version and the cost policy of "
    "that version. An empty list means it is not deployed anywhere the catalog knows of.",
)
def get_deployments(name: ComponentName, principal: CanRead, session: SessionDep) -> DeploymentList:
    try:
        items = service.list_deployments(session, name)
    except service.NotFoundError as exc:
        raise _not_found(exc) from exc
    return DeploymentList(component=name, items=[DeploymentInfo(**i) for i in items])


@router.get(
    "/components/{name}/versions/{version}/manifest",
    response_model=ManifestResponse,
    operation_id="getManifest",
    summary="Get a component manifest",
    description="The component.yaml of a version, as JSON. `version` accepts `latest`.",
)
def get_manifest(
    name: ComponentName, version: VersionParam, principal: CanRead, session: SessionDep
) -> ManifestResponse:
    try:
        found: ComponentVersion = service.get_version(session, name, version)
    except service.NotFoundError as exc:
        raise _not_found(exc) from exc
    return ManifestResponse(
        component=name, version=found.version, status=found.status, manifest=found.manifest
    )


@router.get(
    "/components/{name}/versions/{version}/contracts/{kind}",
    response_model=ContractResponse,
    operation_id="getContract",
    summary="Get a contract of a component version",
    description="The OpenAPI document, the AsyncAPI document, or the JSON Schema of one event "
    "payload (`kind=event` with `type`). `version` accepts `latest`.",
)
def get_contract(
    name: ComponentName,
    version: VersionParam,
    kind: Literal["openapi", "asyncapi", "event"],
    principal: CanRead,
    session: SessionDep,
    type: Annotated[  # noqa: A002 - public query parameter name
        str | None, Query(max_length=200, description="Event type, required for kind=event")
    ] = None,
) -> ContractResponse:
    try:
        found, contract = service.get_contract(session, name, version, kind, type)
    except service.NotFoundError as exc:
        raise _not_found(exc) from exc
    return ContractResponse(
        component=name,
        version=found.version,
        kind=contract.kind,
        event_type=contract.event_type,
        path=contract.path,
        sha256=contract.sha256,
        content=contract.content,
    )


@router.get(
    "/events/{event_type}/producers",
    response_model=EventParticipants,
    operation_id="findEventProducers",
    summary="Find the components that publish an event",
    description="Components whose latest valid version publishes the event type.",
)
def find_event_producers(
    event_type: EventTypeParam, principal: CanRead, session: SessionDep
) -> EventParticipants:
    items = service.event_participants(session, event_type, "provides")
    return EventParticipants(event_type=event_type, items=[Participant(**i) for i in items])


@router.get(
    "/events/{event_type}/consumers",
    response_model=EventParticipants,
    operation_id="findEventConsumers",
    summary="Find the components that consume an event",
    description="Components whose latest valid version consumes the event type, and whether "
    "they require it.",
)
def find_event_consumers(
    event_type: EventTypeParam, principal: CanRead, session: SessionDep
) -> EventParticipants:
    items = service.event_participants(session, event_type, "consumes")
    return EventParticipants(event_type=event_type, items=[Participant(**i) for i in items])


# ---------------------------------------------------------------------- composition


@router.post(
    "/resolutions",
    response_model=ResolutionResponse,
    operation_id="resolveComponents",
    summary="Resolve versions for a set of components",
    description="Chooses the highest valid version of each component, and of the components "
    "they require, that satisfies every range. Reports conflicts instead of failing. "
    "Changes nothing.",
    openapi_extra=READ_ONLY,
)
def resolve_components(
    body: ResolutionRequest, principal: CanRead, session: SessionDep
) -> ResolutionResponse:
    result = service.resolve(session, [c.model_dump() for c in body.components])
    return ResolutionResponse(
        components=[
            ResolvedComponent(name=n, version=v, requested_by=result.requested_by.get(n, []))
            for n, v in result.components.items()
        ],
        added=result.added,
        conflicts=[Conflict.model_validate(c) for c in result.conflicts],
    )


@router.post(
    "/applications/validations",
    response_model=ValidationResponse,
    operation_id="validateApplication",
    summary="Validate an application manifest",
    description="Checks an application.yaml (sent as JSON) with the conventions rules against "
    "the published versions that satisfy each entry. `valid` is true when there are no "
    "errors. Changes nothing.",
    openapi_extra=READ_ONLY,
)
def validate_application(
    body: ValidationRequest, principal: CanRead, session: SessionDep
) -> ValidationResponse:
    return ValidationResponse(**service.validate_application(session, body.application))


@router.post(
    "/applications/drafts",
    response_model=DraftResponse,
    operation_id="draftApplication",
    summary="Draft an application manifest",
    description="Builds an application.yaml for a list of components: resolved versions, "
    "required components and event producers added, resources bound, required configuration "
    "left as CHANGE_ME placeholders listed in `todo`. Validate it after filling the "
    "placeholders. Changes nothing.",
    openapi_extra=READ_ONLY,
)
def draft_application(body: DraftRequest, principal: CanRead, session: SessionDep) -> DraftResponse:
    result = service.draft_application(
        session,
        name=body.name,
        description=body.description,
        requests=[c.model_dump() for c in body.components],
        providers=body.providers,
        add_event_producers=body.add_event_producers,
    )
    result["conflicts"] = [Conflict.model_validate(c) for c in result["conflicts"]]
    return DraftResponse(**result)


# ---------------------------------------------------------------------- deployments


@router.put(
    "/components/{name}/deployments/{environment}",
    response_model=DeploymentInfo,
    operation_id="reportDeployment",
    summary="Record where a component runs",
    description="Called by the deploy pipeline after a release: the version now running in the "
    "environment replaces the previous one. The version must be a valid indexed version. "
    "Requires necsora-catalog:report (OIDC scope, or the report key of a pipeline).",
)
def report_deployment(
    name: ComponentName,
    environment: Environment,
    body: DeploymentReport,
    principal: CanReport,
    session: SessionDep,
) -> DeploymentInfo:
    try:
        service.report_deployment(
            session, name, environment, body.version, body.url, principal.subject
        )
        items = service.list_deployments(session, name)
    except service.NotFoundError as exc:
        raise _not_found(exc) from exc
    logger.info(
        "Deployment reported",
        extra={"component": name, "environment": environment, "version": body.version},
    )
    return DeploymentInfo(**next(i for i in items if i["environment"] == environment))


@router.delete(
    "/components/{name}/deployments/{environment}",
    status_code=204,
    operation_id="removeDeployment",
    summary="Record that a component no longer runs in an environment",
    description="Called when a component is retired from an environment. Requires "
    "necsora-catalog:report (OIDC scope, or the report key of a pipeline).",
)
def remove_deployment(
    name: ComponentName, environment: Environment, principal: CanReport, session: SessionDep
) -> None:
    try:
        service.remove_deployment(session, name, environment)
    except service.NotFoundError as exc:
        raise _not_found(exc) from exc


# ---------------------------------------------------------------------- admin


@router.post(
    "/syncs",
    status_code=202,
    response_model=SyncAccepted,
    operation_id="syncCatalog",
    summary="Re-index the catalog",
    description="Starts indexing new or moved releases of one repository, or of all. "
    "Requires necsora-catalog:admin.",
)
def sync_catalog(
    body: SyncRequest, principal: CanAdmin, request: Request, background: BackgroundTasks
) -> SyncAccepted:
    indexer = request.app.state.indexer
    background.add_task(indexer.sync, body.repository)
    logger.info(
        "Sync requested", extra={"repository": body.repository, "subject": principal.subject}
    )
    return SyncAccepted(status="started", repository=body.repository)
