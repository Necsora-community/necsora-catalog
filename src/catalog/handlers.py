"""Event consumers.

Each handler runs at most once per event id, inside a database transaction that also
records the event as processed: write your effects with the given session and do not
commit it yourself. If the handler raises, nothing is committed and the broker
redelivers the event.

Remember to declare consumed events in component.yaml (consumes.events).
"""

from necsora_core.events import EventBus


def register(bus: EventBus) -> None:
    # Example:
    #
    # @bus.handler("com.necsora.identity.user.created")
    # def on_user_created(session, event):
    #     session.add(Profile(user_id=event["data"]["userId"], tenant_id=event["tenantid"]))
    pass
