"""Notification-service business telemetry (bounded labels only)."""
from prometheus_client import Counter

from . import telemetry

KNOWN_TYPES = {"BOOKING_CONFIRMED", "BOOKING_CANCELLED"}

NOTIFICATIONS = Counter(
    "notifications_total", "Notification requests by type and result",
    ["type", "result"])   # result: recorded | dropped (injected 503) | rejected (400)


def count(kind: str, result: str) -> None:
    # `type` comes from the caller as free text: collapse unknown values to keep cardinality bounded.
    NOTIFICATIONS.labels(kind if kind in KNOWN_TYPES else "other", result).inc(
        exemplar=telemetry.exemplar(keep=result != "recorded"))


# Pre-create series at 0 (baseline for increase()/rate()).
for _t in ("BOOKING_CONFIRMED", "BOOKING_CANCELLED", "other"):
    for _r in ("recorded", "dropped", "rejected"):
        NOTIFICATIONS.labels(_t, _r)
