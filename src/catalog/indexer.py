"""Indexing: read a release from a source, validate it with the conventions, store an
immutable snapshot and announce the result as an event."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

import yaml
from necsora_conventions import best_version, check_component
from necsora_core import new_ulid
from necsora_core.events import EventBus
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from . import COMPONENT
from .models import REJECTED, VALID, Component, ComponentVersion, Contract, EventLink, Operation
from .sources import MANIFEST, ComponentSource, Release, normalize_path

logger = logging.getLogger(__name__)

VERSION_INDEXED = f"com.necsora.{COMPONENT}.version.indexed"
VERSION_REJECTED = f"com.necsora.{COMPONENT}.version.rejected"
ASYNCAPI_PATH = "events/asyncapi.yaml"
HTTP_METHODS = ("get", "post", "put", "patch", "delete")


@dataclass
class SyncReport:
    indexed: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    unchanged: int = 0
    skipped: list[str] = field(default_factory=list)  # tags without a component.yaml


class _CachedReader:
    def __init__(self, source: ComponentSource, release: Release) -> None:
        self.source, self.release, self.cache = source, release, {}

    def __call__(self, path: str) -> str | None:
        clean = normalize_path(path)
        if clean is None:
            return None
        if clean not in self.cache:
            self.cache[clean] = self.source.read_text(self.release, clean)
        return self.cache[clean]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _operations(openapi_text: str) -> list[dict]:
    spec = yaml.safe_load(openapi_text)
    ops = []
    for path, item in (spec or {}).get("paths", {}).items():
        for method in HTTP_METHODS:
            op = (item or {}).get(method)
            if isinstance(op, dict) and op.get("operationId"):
                ops.append(
                    {
                        "operation_id": op["operationId"],
                        "method": method.upper(),
                        "path": path,
                        "summary": op.get("summary"),
                    }
                )
    return ops


class Indexer:
    def __init__(
        self, source: ComponentSource, session_factory: sessionmaker[Session], bus: EventBus
    ) -> None:
        self.source = source
        self.session_factory = session_factory
        self.bus = bus

    # ------------------------------------------------------------------ public

    def sync(self, repository: str | None = None) -> SyncReport:
        """Index every new or moved release (of one repository, or of all)."""
        report = SyncReport()
        for release in self.source.list_releases(repository):
            try:
                outcome = self.index_release(release)
            except Exception:  # noqa: BLE001 - one broken release must not stop the sync
                logger.exception("Indexing failed", extra={"repository": release.repository})
                continue
            label = f"{release.repository}@{release.version}"
            if outcome == "unchanged":
                report.unchanged += 1
            elif outcome == "skipped":
                report.skipped.append(label)
            elif outcome == REJECTED:
                report.rejected.append(label)
            else:
                report.indexed.append(label)
        logger.info(
            "Catalog sync finished",
            extra={
                "indexed": len(report.indexed),
                "rejected": len(report.rejected),
                "unchanged": report.unchanged,
            },
        )
        return report

    def index_release(self, release: Release) -> str:
        """Returns 'valid', 'rejected', 'unchanged' or 'skipped'."""
        read = _CachedReader(self.source, release)
        manifest_text = read(MANIFEST)
        if manifest_text is None:
            return "skipped"  # not a component repository at this tag

        with self.session_factory() as session:
            existing = session.scalar(
                select(ComponentVersion).where(
                    ComponentVersion.component_name == release.repository,
                    ComponentVersion.version == release.version,
                )
            )
            if existing is not None and existing.commit == release.commit:
                return "unchanged"
            if existing is not None:
                logger.warning(
                    "Tag moved: re-indexing",
                    extra={"repository": release.repository, "tag": release.tag},
                )
                session.delete(existing)
                session.flush()

            manifest, errors = self._validate(release, manifest_text, read)
            status = VALID if not errors else REJECTED
            component = self._component(session, release, manifest if status == VALID else None)
            version = ComponentVersion(
                id=new_ulid(),
                component_name=component.name,
                version=release.version,
                tag=release.tag,
                commit=release.commit,
                status=status,
                errors=errors,
                manifest=manifest,
                indexed_at=datetime.now(UTC),
            )
            session.add(version)
            if status == VALID:
                self._snapshot(version, manifest, read)
            session.flush()
            self._refresh_latest(session, component)

            data = {
                "component": component.name,
                "version": release.version,
                "commit": release.commit,
            }
            if status == VALID:
                provided = manifest.get("provides", {}).get("events", [])
                data |= {
                    "providedEvents": [e["type"] for e in provided],
                    "operations": len(version.operations),
                }
                self.bus.publish(
                    session, VERSION_INDEXED, data, subject=f"{component.name}@{release.version}"
                )
            else:
                self.bus.publish(
                    session,
                    VERSION_REJECTED,
                    data | {"errors": errors},
                    subject=f"{component.name}@{release.version}",
                )
            session.commit()
            logger.info(
                "Release indexed",
                extra={
                    "repository": release.repository,
                    "version": release.version,
                    "status": status,
                },
            )
            return status

    # ------------------------------------------------------------------ steps

    def _validate(
        self, release: Release, text: str, read: _CachedReader
    ) -> tuple[dict | None, list[str]]:
        try:
            manifest = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            return None, [f"component.yaml is not valid YAML: {exc}"]
        if not isinstance(manifest, dict):
            return None, ["component.yaml must be a mapping"]

        errors = check_component(
            manifest, check_files=True, file_exists=lambda ref: read(ref) is not None
        )
        if errors:
            return manifest, errors
        meta = manifest["metadata"]
        if meta["name"] != release.repository:
            errors.append(
                f"metadata.name '{meta['name']}' must match the repository '{release.repository}'"
            )
        if meta["version"] != release.version:
            errors.append(
                f"metadata.version '{meta['version']}' does not match the tag '{release.tag}'"
            )
        api = manifest.get("provides", {}).get("api")
        if api:
            try:
                yaml.safe_load(read(api["openapi"]) or "")
            except yaml.YAMLError as exc:
                errors.append(f"{api['openapi']} is not valid YAML: {exc}")
        return manifest, errors

    def _component(self, session: Session, release: Release, manifest: dict | None) -> Component:
        component = session.get(Component, release.repository)
        if component is None:
            component = Component(name=release.repository, repository=release.repository, tags=[])
            session.add(component)
        component.updated_at = datetime.now(UTC)
        return component

    def _snapshot(self, version: ComponentVersion, manifest: dict, read: _CachedReader) -> None:
        provides = manifest.get("provides", {})
        api = provides.get("api")
        if api:
            text = read(api["openapi"]) or ""
            version.contracts.append(
                Contract(
                    id=new_ulid(),
                    kind="openapi",
                    event_type=None,
                    path=normalize_path(api["openapi"]),
                    content=text,
                    sha256=_sha(text),
                )
            )
            for op in _operations(text):
                version.operations.append(Operation(id=new_ulid(), **op))
        asyncapi = read(ASYNCAPI_PATH)
        if asyncapi is not None:
            version.contracts.append(
                Contract(
                    id=new_ulid(),
                    kind="asyncapi",
                    event_type=None,
                    path=ASYNCAPI_PATH,
                    content=asyncapi,
                    sha256=_sha(asyncapi),
                )
            )
        for event in provides.get("events", []):
            version.event_links.append(
                EventLink(id=new_ulid(), event_type=event["type"], role="provides", required=False)
            )
            if "schema" in event:
                text = read(event["schema"]) or ""
                version.contracts.append(
                    Contract(
                        id=new_ulid(),
                        kind="event",
                        event_type=event["type"],
                        path=normalize_path(event["schema"]),
                        content=text,
                        sha256=_sha(text),
                    )
                )
        for event in manifest.get("consumes", {}).get("events", []):
            version.event_links.append(
                EventLink(
                    id=new_ulid(),
                    event_type=event["type"],
                    role="consumes",
                    required=bool(event.get("required", False)),
                )
            )

    def _refresh_latest(self, session: Session, component: Component) -> None:
        """The component's summary follows its highest valid version."""
        valid = {
            v.version: v
            for v in session.scalars(
                select(ComponentVersion).where(
                    ComponentVersion.component_name == component.name,
                    ComponentVersion.status == VALID,
                )
            )
        }
        latest = best_version(list(valid), None)
        component.latest_version = latest
        if latest is None:
            return
        meta = valid[latest].manifest["metadata"]
        agent = valid[latest].manifest.get("agent", {})
        component.description = meta.get("description")
        component.tags = list(meta.get("tags", []))
        component.maturity = meta.get("maturity", "experimental")
        component.repository = meta.get("repository") or component.repository
        component.agent_summary = (agent.get("summary") or "").strip() or None
