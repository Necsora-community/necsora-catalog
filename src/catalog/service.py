"""Catalog queries and composition logic (resolution, validation, drafting)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import yaml
from necsora_conventions import best_version, check_application, is_valid_range, satisfies
from necsora_core import new_ulid
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .models import (
    ENVIRONMENTS,
    VALID,
    Component,
    ComponentVersion,
    Contract,
    Deployment,
    EventLink,
)

# Default application resource names by type, used when drafting
RESOURCE_NAMES = {
    "postgres": "db",
    "broker": "bus",
    "smtp": "mail",
    "llm": "model",
    "redis": "cache",
    "object-storage": "storage",
}
PLACEHOLDER = "CHANGE_ME"
MAX_RESOLUTION_STEPS = 5000


class NotFoundError(LookupError):
    pass


# ---------------------------------------------------------------------- reads


def search_components(
    session: Session,
    *,
    query: str | None,
    tag: str | None,
    maturity: str | None,
    provides_event: str | None,
    include_rejected: bool,
    limit: int,
    cursor: str | None,
) -> tuple[list[Component], str | None]:
    stmt = select(Component).order_by(Component.name)
    if not include_rejected:
        stmt = stmt.where(Component.latest_version.is_not(None))
    if query:
        like = f"%{query.lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Component.name).like(like),
                func.lower(func.coalesce(Component.description, "")).like(like),
                func.lower(func.coalesce(Component.agent_summary, "")).like(like),
            )
        )
    if maturity:
        stmt = stmt.where(Component.maturity == maturity)
    if provides_event:
        producers = (
            select(ComponentVersion.component_name)
            .join(EventLink)
            .where(
                EventLink.event_type == provides_event,
                EventLink.role == "provides",
                ComponentVersion.status == VALID,
                ComponentVersion.version == Component.latest_version,
            )
        )
        stmt = stmt.where(Component.name.in_(producers))
    if cursor:
        stmt = stmt.where(Component.name > cursor)
    rows = list(session.scalars(stmt))
    if tag:  # tags live in a JSON column: filter in Python, portable across databases
        rows = [c for c in rows if tag in (c.tags or [])]
    page = rows[:limit]
    return page, (page[-1].name if len(rows) > limit else None)


def get_component(session: Session, name: str) -> Component:
    component = session.get(Component, name)
    if component is None:
        raise NotFoundError(f"Component {name} is not in the catalog")
    return component


def list_versions(session: Session, name: str) -> list[ComponentVersion]:
    get_component(session, name)
    versions = list(
        session.scalars(select(ComponentVersion).where(ComponentVersion.component_name == name))
    )
    from necsora_conventions import version_key

    return sorted(versions, key=lambda v: version_key(v.version), reverse=True)


def get_version(session: Session, name: str, version: str) -> ComponentVersion:
    """``version`` is an exact version or 'latest' (the highest valid one)."""
    component = get_component(session, name)
    if version == "latest":
        if component.latest_version is None:
            raise NotFoundError(f"Component {name} has no valid version")
        version = component.latest_version
    found = session.scalar(
        select(ComponentVersion).where(
            ComponentVersion.component_name == name, ComponentVersion.version == version
        )
    )
    if found is None:
        raise NotFoundError(f"Version {version} of {name} is not in the catalog")
    return found


def get_contract(
    session: Session, name: str, version: str, kind: str, event_type: str | None
) -> tuple[ComponentVersion, Contract]:
    found = get_version(session, name, version)
    for contract in found.contracts:
        if contract.kind == kind and (kind != "event" or contract.event_type == event_type):
            return found, contract
    detail = f"{kind} contract" + (f" for {event_type}" if event_type else "")
    raise NotFoundError(f"No {detail} in {name}@{found.version}")


def list_deployments(session: Session, name: str) -> list[dict[str, Any]]:
    """Where a component runs, test before production, with the cost policy of what runs."""
    component = get_component(session, name)
    rows = session.scalars(select(Deployment).where(Deployment.component_name == name))
    manifests = {
        v.version: v.manifest or {}
        for v in session.scalars(
            select(ComponentVersion).where(ComponentVersion.component_name == name)
        )
    }
    order = {env: i for i, env in enumerate(ENVIRONMENTS)}
    return [
        {
            "environment": d.environment,
            "version": d.version,
            "url": d.url,
            "up_to_date": d.version == component.latest_version,
            "cost": manifests.get(d.version, {}).get("cost"),
            "reported_at": d.reported_at,
        }
        for d in sorted(rows, key=lambda d: order.get(d.environment, len(order)))
    ]


def report_deployment(
    session: Session, name: str, environment: str, version: str, url: str | None, reporter: str
) -> Deployment:
    """Record that ``version`` of a component now runs in ``environment`` (insert or replace)."""
    found = get_version(session, name, version)  # NotFoundError for an unknown version
    if found.status != VALID:
        raise NotFoundError(f"Version {version} of {name} was rejected and cannot be deployed")
    deployment = session.scalar(
        select(Deployment).where(
            Deployment.component_name == name, Deployment.environment == environment
        )
    )
    if deployment is None:
        deployment = Deployment(id=new_ulid(), component_name=name, environment=environment)
        session.add(deployment)
    deployment.version, deployment.url = found.version, url
    deployment.reported_by, deployment.reported_at = reporter, datetime.now(UTC)
    session.commit()
    return deployment


def remove_deployment(session: Session, name: str, environment: str) -> None:
    deployment = session.scalar(
        select(Deployment).where(
            Deployment.component_name == name, Deployment.environment == environment
        )
    )
    if deployment is None:
        raise NotFoundError(f"{name} has no deployment in {environment}")
    session.delete(deployment)
    session.commit()


def event_participants(session: Session, event_type: str, role: str) -> list[dict[str, Any]]:
    """Latest valid versions that provide or consume an event type."""
    rows = session.execute(
        select(Component.name, ComponentVersion.version, EventLink.required)
        .join(ComponentVersion, ComponentVersion.component_name == Component.name)
        .join(EventLink, EventLink.version_id == ComponentVersion.id)
        .where(
            EventLink.event_type == event_type,
            EventLink.role == role,
            ComponentVersion.status == VALID,
            ComponentVersion.version == Component.latest_version,
        )
        .order_by(Component.name)
    ).all()
    return [
        {
            "component": name,
            "version": version,
            **({"required": required} if role == "consumes" else {}),
        }
        for name, version, required in rows
    ]


# ---------------------------------------------------------------------- resolution


@dataclass
class Resolution:
    components: dict[str, str] = field(default_factory=dict)  # name -> version
    requested_by: dict[str, list[str]] = field(default_factory=dict)
    added: list[str] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)


def _valid_versions(session: Session, name: str) -> dict[str, dict]:
    return {
        v.version: v.manifest
        for v in session.scalars(
            select(ComponentVersion).where(
                ComponentVersion.component_name == name, ComponentVersion.status == VALID
            )
        )
    }


def resolve(session: Session, requests: list[dict[str, str | None]]) -> Resolution:
    """Choose versions for the requested components and everything they require.

    Backtracking search: the newest versions are tried first, in request order, and an older
    version is used only when a newer one makes the set unsatisfiable. When no complete
    solution exists, the conflicts of the best-effort (newest) choice are reported."""
    available: dict[str, dict[str, dict]] = {}

    def versions_of(name: str) -> dict[str, dict]:
        if name not in available:
            available[name] = _valid_versions(session, name)
        return available[name]

    def deps(name: str, version: str) -> list[dict]:
        return versions_of(name)[version].get("requires", {}).get("components", [])

    def ok(version: str, ranges: list[tuple[str | None, str]]) -> bool:
        return all(
            spec in (None, "", "latest") or (is_valid_range(spec) and satisfies(version, spec))
            for spec, _who in ranges
        )

    def candidates(name: str, ranges: list[tuple[str | None, str]]) -> list[str]:
        from necsora_conventions import version_key

        return sorted(
            (v for v in versions_of(name) if ok(v, ranges)), key=version_key, reverse=True
        )

    initial: dict[str, list[tuple[str | None, str]]] = {}
    for r in requests:
        initial.setdefault(r["name"], []).append((r.get("version"), "(request)"))
    order = list(dict.fromkeys(r["name"] for r in requests))
    budget = [MAX_RESOLUTION_STEPS]

    def solve(assign, pending, constraints):
        if budget[0] <= 0:
            return None
        budget[0] -= 1
        if not pending:
            return assign, constraints
        name, rest = pending[0], pending[1:]
        if name in assign:
            return solve(assign, rest, constraints)
        for version in candidates(name, constraints.get(name, [])):
            new_constraints = {k: list(v) for k, v in constraints.items()}
            new_pending = list(rest)
            consistent = True
            for dep in deps(name, version):
                new_constraints.setdefault(dep["name"], []).append(
                    (dep["version"], f"{name}@{version}")
                )
                if dep["name"] in assign:
                    if not ok(assign[dep["name"]], [(dep["version"], "")]):
                        consistent = False
                        break
                elif dep["name"] not in new_pending:
                    new_pending.append(dep["name"])
            if consistent:
                found = solve({**assign, name: version}, new_pending, new_constraints)
                if found:
                    return found
        return None

    found = solve({}, order, initial)
    if found:
        selected, constraints = found
        conflicts: list[dict[str, Any]] = []
    else:
        selected, constraints, conflicts = _best_effort(
            initial, order, versions_of, deps, candidates
        )

    result = Resolution(components=dict(sorted(selected.items())), conflicts=conflicts)
    for name, ranges in constraints.items():
        result.requested_by[name] = [who for _s, who in ranges]
    result.added = sorted(n for n in selected if n not in initial)
    return result


def _best_effort(initial, order, versions_of, deps, candidates):
    """Newest versions everywhere; report each component whose constraints cannot all hold."""
    selected: dict[str, str] = {}
    constraints = {k: list(v) for k, v in initial.items()}
    pending = list(order)
    conflicts: list[dict[str, Any]] = []
    while pending:
        name = pending.pop(0)
        if name in selected or any(c["component"] == name for c in conflicts):
            continue
        picks = candidates(name, constraints.get(name, []))
        if not picks:
            reason = (
                "no valid version satisfies every constraint"
                if versions_of(name)
                else "unknown component or no valid version"
            )
            conflicts.append(
                {
                    "component": name,
                    "constraints": [
                        {"range": s or "latest", "requiredBy": w}
                        for s, w in constraints.get(name, [])
                    ],
                    "reason": reason,
                }
            )
            continue
        selected[name] = picks[0]
        for dep in deps(name, picks[0]):
            constraints.setdefault(dep["name"], []).append((dep["version"], f"{name}@{picks[0]}"))
            if dep["name"] in selected and dep["name"] not in [c["component"] for c in conflicts]:
                # already chosen: re-check it against the new constraint
                if not candidates(dep["name"], constraints[dep["name"]]).count(
                    selected[dep["name"]]
                ):
                    del selected[dep["name"]]
                    pending.insert(0, dep["name"])
            elif dep["name"] not in pending:
                pending.append(dep["name"])
    return selected, constraints, conflicts


def manifests_for(session: Session, components: dict[str, str]) -> dict[str, dict]:
    return {name: _valid_versions(session, name)[version] for name, version in components.items()}


# ---------------------------------------------------------------------- applications


def validate_application(session: Session, application: dict[str, Any]) -> dict[str, Any]:
    """Validate with the conventions rules, against the highest published versions that
    satisfy each entry's range."""
    catalog: dict[str, dict] = {}
    resolved: dict[str, str] = {}
    entries = application.get("components") if isinstance(application, dict) else None
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            continue
        versions = _valid_versions(session, entry["name"])
        spec = entry.get("version") if isinstance(entry.get("version"), str) else None
        pick = best_version(list(versions), spec) or best_version(list(versions), None)
        if pick:
            catalog[entry["name"]] = versions[pick]
            resolved[entry["name"]] = pick
    errors = check_application(application, None, catalog)
    for entry in entries if isinstance(entries, list) else []:
        config = entry.get("config") if isinstance(entry, dict) else None
        if isinstance(config, dict):
            errors += [
                f"'{entry.get('name')}': {key} is still the placeholder {PLACEHOLDER}"
                for key, value in config.items()
                if value == PLACEHOLDER
            ]
    return {"valid": not errors, "errors": errors, "resolvedVersions": resolved}


def draft_application(
    session: Session,
    *,
    name: str,
    description: str,
    requests: list[dict[str, str | None]],
    providers: dict[str, str],
    add_event_producers: bool,
) -> dict[str, Any]:
    """Build a complete application.yaml: resolved versions, missing dependencies and event
    producers added, resources bound, required configuration listed as placeholders."""
    requests = [dict(r) for r in requests]
    resolution = resolve(session, requests)
    added_for_events: list[str] = []
    for _ in range(5):
        if not add_event_producers or resolution.conflicts:
            break
        manifests = manifests_for(session, resolution.components)
        provided = {
            e["type"] for m in manifests.values() for e in m.get("provides", {}).get("events", [])
        }
        missing = {
            e["type"]
            for m in manifests.values()
            for e in m.get("consumes", {}).get("events", [])
            if e.get("required") and e["type"] not in provided
        }
        new = []
        for event_type in sorted(missing):
            producers = event_participants(session, event_type, "provides")
            if producers and producers[0]["component"] not in resolution.components:
                new.append(producers[0]["component"])
        if not new:
            break
        added_for_events += new
        requests += [{"name": n, "version": None} for n in new]
        resolution = resolve(session, requests)

    manifests = manifests_for(session, resolution.components)
    resources: dict[str, str] = {}  # app resource name -> type
    components, todo = [], []
    for comp_name, version in resolution.components.items():
        manifest = manifests[comp_name]
        major_minor = ".".join(version.split(".")[:2])
        entry: dict[str, Any] = {"name": comp_name, "version": f"^{major_minor}"}
        bindings = {}
        for res in manifest.get("requires", {}).get("resources", []):
            app_name = RESOURCE_NAMES.get(res["type"], res["type"].replace("-", "_"))
            resources.setdefault(app_name, res["type"])
            if res["name"] != app_name:
                bindings[res["name"]] = app_name
        if bindings:
            entry["bindings"] = bindings
        config, secrets = {}, []
        for var in manifest.get("config", []):
            if not var.get("required") or "default" in var:
                continue
            if var.get("secret"):
                secrets.append(var["name"])
                todo.append(
                    f"{comp_name}: provide secret {var['name']} at deploy time "
                    f"({var['description']})"
                )
            else:
                config[var["name"]] = PLACEHOLDER
                todo.append(f"{comp_name}: set {var['name']} ({var['description']})")
        if config:
            entry["config"] = config
        if secrets:
            entry["secretRef"] = secrets
        components.append(entry)

    application: dict[str, Any] = {
        "apiVersion": "necsora.com/v0",
        "kind": "Application",
        "metadata": {"name": name, "version": "0.1.0", "description": description},
        "resources": [
            {
                "name": res_name,
                "type": res_type,
                **({"provider": providers[res_type]} if res_type in providers else {}),
            }
            for res_name, res_type in sorted(resources.items())
        ],
        "components": components,
    }
    routes = [
        {"component": c, "path": f"/{c}"}
        for c in resolution.components
        if manifests[c].get("provides", {}).get("api")
    ]
    if routes:
        application["gateway"] = {"routes": routes}
    if not application["resources"]:
        del application["resources"]

    return {
        "application": application,
        "yaml": yaml.safe_dump(application, sort_keys=False, allow_unicode=True),
        "added": sorted(set(resolution.added) | set(added_for_events)),
        "todo": todo,
        "conflicts": resolution.conflicts,
    }
