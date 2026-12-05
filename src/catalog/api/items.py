"""Example resource showing the conventions: scopes, tenant isolation, cursor
pagination, camelCase JSON, Problem Details errors and events published through the
transactional outbox. Replace it with your own."""

import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from necsora_core import NotFound, Principal, new_ulid, require_scopes
from necsora_core.events import EventBus
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import COMPONENT, MULTI_TENANT
from ..db import get_session
from ..models import Item

logger = logging.getLogger(__name__)

router = APIRouter(tags=["items"])

CanRead = Annotated[Principal, Depends(require_scopes(f"{COMPONENT}:read", tenant=MULTI_TENANT))]
CanWrite = Annotated[Principal, Depends(require_scopes(f"{COMPONENT}:write", tenant=MULTI_TENANT))]
SessionDep = Annotated[Session, Depends(get_session)]


def get_bus(request: Request) -> EventBus:
    return request.app.state.bus


BusDep = Annotated[EventBus, Depends(get_bus)]

ITEM_CREATED = f"com.necsora.{COMPONENT}.item.created"
ITEM_DELETED = f"com.necsora.{COMPONENT}.item.deleted"


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


class ItemCreate(CamelModel):
    name: str = Field(min_length=1, max_length=200)


class ItemOut(CamelModel):
    id: str
    name: str
    created_at: datetime


class ItemPage(CamelModel):
    items: list[ItemOut]
    next_cursor: str | None = None


def tenant_of(principal: Principal) -> str:
    # The tenant always comes from the token, never from request parameters.
    return (principal.tenant_id or "default") if MULTI_TENANT else "default"


def _get_owned(session: Session, principal: Principal, item_id: str) -> Item:
    item = session.get(Item, item_id)
    if item is None or item.tenant_id != tenant_of(principal):
        raise NotFound(f"Item {item_id} does not exist")
    return item


@router.post(
    "/items",
    status_code=201,
    response_model=ItemOut,
    operation_id="createItem",
    summary="Create an item",
)
def create_item(body: ItemCreate, principal: CanWrite, session: SessionDep, bus: BusDep) -> Item:
    item = Item(
        id=new_ulid(),
        tenant_id=tenant_of(principal),
        name=body.name,
        created_at=datetime.now(UTC),
    )
    session.add(item)
    # Same transaction as the insert: the event exists if and only if the item does.
    bus.publish(session, ITEM_CREATED, {"itemId": item.id, "name": item.name}, subject=item.id)
    session.commit()
    logger.info("Item created", extra={"itemId": item.id, "subject": principal.subject})
    return item


@router.get("/items", response_model=ItemPage, operation_id="listItems", summary="List items")
def list_items(
    principal: CanRead,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=26)] = None,
) -> ItemPage:
    query = select(Item).where(Item.tenant_id == tenant_of(principal)).order_by(Item.id)
    if cursor:
        query = query.where(Item.id > cursor)
    rows = list(session.scalars(query.limit(limit + 1)))
    page, more = rows[:limit], len(rows) > limit
    return ItemPage(
        items=[ItemOut.model_validate(row) for row in page],
        next_cursor=page[-1].id if more else None,
    )


@router.get(
    "/items/{item_id}", response_model=ItemOut, operation_id="getItem", summary="Get an item"
)
def get_item(item_id: str, principal: CanRead, session: SessionDep) -> Item:
    return _get_owned(session, principal, item_id)


@router.delete(
    "/items/{item_id}", status_code=204, operation_id="deleteItem", summary="Delete an item"
)
def delete_item(item_id: str, principal: CanWrite, session: SessionDep, bus: BusDep) -> Response:
    session.delete(_get_owned(session, principal, item_id))
    bus.publish(session, ITEM_DELETED, {"itemId": item_id}, subject=item_id)
    session.commit()
    logger.info("Item deleted", extra={"itemId": item_id, "subject": principal.subject})
    return Response(status_code=204)
