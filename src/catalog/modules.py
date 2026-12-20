"""The components a customer chooses to use.

A person (signed in with Clerk) sees every listed component with its cost policy and turns
each on or off, choosing the most their agent tokens may do there (``read`` or ``admin``).
The token endpoint signs tokens only for components that are turned on. Costs are shown as
the authors declared them: nothing is charged here.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from necsora_core import NotFound, new_ulid
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import COMPONENT
from .models import ACCESS_LEVELS, Component, ComponentVersion, CustomerModule


def _now() -> datetime:
    return datetime.now(UTC)


def listed_components(session: Session) -> list[Component]:
    """What a customer can choose from: not the catalog itself, nothing an operator hid."""
    return list(
        session.scalars(
            select(Component)
            .where(Component.listed.is_(True), Component.name != COMPONENT)
            .order_by(Component.name)
        )
    )


def _latest_manifests(session: Session, components: list[Component]) -> dict[str, dict[str, Any]]:
    wanted = {c.name: c.latest_version for c in components if c.latest_version}
    if not wanted:
        return {}
    rows = session.scalars(
        select(ComponentVersion).where(ComponentVersion.component_name.in_(wanted))
    )
    return {
        v.component_name: v.manifest or {}
        for v in rows
        if wanted.get(v.component_name) == v.version
    }


def catalog_for(session: Session, customer_id: str) -> list[dict[str, Any]]:
    """Every listed component, its cost policy, and the customer's choice (``access``)."""
    components = listed_components(session)
    manifests = _latest_manifests(session, components)
    chosen = {
        m.component_name: m
        for m in session.scalars(
            select(CustomerModule).where(CustomerModule.customer_id == customer_id)
        )
    }
    return [
        {
            "name": c.name,
            "description": c.description,
            "tags": c.tags or [],
            "maturity": c.maturity,
            "latest_version": c.latest_version,
            "agent_summary": c.agent_summary,
            "cost": manifests.get(c.name, {}).get("cost"),
            "enabled": c.name in chosen,
            "access": chosen[c.name].access if c.name in chosen else None,
            "enabled_at": chosen[c.name].enabled_at if c.name in chosen else None,
        }
        for c in components
    ]


def enable(session: Session, customer_id: str, name: str, access: str) -> None:
    """Turn a component on (or change the access level) for a customer."""
    if access not in ACCESS_LEVELS:
        raise ValueError(f"access must be one of {ACCESS_LEVELS}")
    component = session.get(Component, name)
    if component is None or not component.listed or name == COMPONENT:
        raise NotFound(f"Component {name} is not available")
    row = session.scalar(
        select(CustomerModule).where(
            CustomerModule.customer_id == customer_id, CustomerModule.component_name == name
        )
    )
    moment = _now()
    if row is None:
        session.add(
            CustomerModule(
                id=new_ulid(),
                customer_id=customer_id,
                component_name=name,
                access=access,
                enabled_at=moment,
                updated_at=moment,
            )
        )
    elif row.access != access:
        row.access, row.updated_at = access, moment
    session.commit()


def disable(session: Session, customer_id: str, name: str) -> None:
    row = session.scalar(
        select(CustomerModule).where(
            CustomerModule.customer_id == customer_id, CustomerModule.component_name == name
        )
    )
    if row is not None:
        session.delete(row)
        session.commit()


def chosen_access(session: Session, customer_id: str, name: str) -> str | None:
    """The access level the customer chose for a component, or None if it is not turned on
    (or an operator has since hidden it)."""
    row = session.execute(
        select(CustomerModule.access)
        .join(Component, Component.name == CustomerModule.component_name)
        .where(
            CustomerModule.customer_id == customer_id,
            CustomerModule.component_name == name,
            Component.listed.is_(True),
        )
    ).first()
    return row[0] if row else None


def set_listed(session: Session, name: str, listed: bool) -> Component:
    component = session.get(Component, name)
    if component is None:
        raise NotFound(f"Component {name} is not in the catalog")
    component.listed = listed
    session.commit()
    return component
