"""Booking-service business telemetry: bounded Prometheus metrics + span helpers.

Label policy: corridor (3 values), status (4), outcome / error_code (fixed sets).
NEVER bookingId, seats, e-mail or idempotency key as a label - those go on spans/logs only.
"""
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from prometheus_client import Counter, Histogram

from . import telemetry

tracer = trace.get_tracer("booking-service")

CORRIDORS = {1: "western", 2: "central", 3: "harbour"}


def corridor_of(event_id) -> str:
    return CORRIDORS.get(event_id, "other")


BOOKING_TRANSITIONS = Counter(
    "booking_transitions_total",
    "Bookings entering a state (booking completion funnel)",
    ["corridor", "status"])           # status: HELD CONFIRMED CANCELLED EXPIRED

BOOKING_REJECTIONS = Counter(
    "booking_rejections_total",
    "Create/pay/cancel calls rejected with a business error",
    ["corridor", "operation", "error_code"])

PAYMENT_ATTEMPTS = Counter(
    "payment_attempts_total",
    "Payment attempts by outcome",
    ["corridor", "outcome"])          # approved | failed | refund_required

IDEMPOTENCY = Counter(
    "idempotency_events_total",
    "BR4 events: replay (same key, same result), conflict (409), key_reuse (422)",
    ["kind"])

REFUND_REQUIRED = Counter(
    "refund_required_total",
    "Payments taken but ticket not issued (money in limbo)",
    ["corridor"])

REFUND_REQUIRED_INR = Counter(
    "refund_required_inr_total",
    "Rupees (INR) taken without issuing a ticket",
    ["corridor"])

PAY_TO_TICKET = Histogram(
    "pay_to_ticket_seconds",
    "Time from pay request accepted to booking CONFIRMED",
    ["corridor"],
    buckets=(0.1, 0.25, 0.5, 1, 2, 3, 5, 8, 15))

DEPENDENCY_CALLS = Counter(
    "dependency_calls_total",
    "Outbound calls to other services",
    ["target", "result"])             # result: ok | timeout | unreachable | error


def transition(event_id, status: str) -> None:
    BOOKING_TRANSITIONS.labels(corridor_of(event_id), status).inc()


def rejection(event_id, operation: str, error_code: str) -> None:
    BOOKING_REJECTIONS.labels(corridor_of(event_id), operation, error_code).inc(
        exemplar=telemetry.exemplar(keep=True))


@contextmanager
def span(name: str, **attrs):
    """A child span with business attributes; exceptions mark it ERROR and propagate."""
    with tracer.start_as_current_span(name) as sp:
        for k, v in attrs.items():
            if v is not None:
                sp.set_attribute(k.replace("__", "."), v)
        try:
            yield sp
        except Exception as exc:  # recorded, then re-raised unchanged
            sp.record_exception(exc)
            sp.set_status(Status(StatusCode.ERROR, type(exc).__name__))
            raise


def flag_refund_required(sp, booking_id: str, payment_id, amount, event_id, reason: str) -> None:
    """Mark the CURRENT trace as a money-in-limbo case so tail sampling keeps it at 100%."""
    corridor = corridor_of(event_id)
    sp.set_attribute("refund.required", "true")
    sp.set_attribute("refund.reason", reason)
    sp.set_attribute("booking.id", booking_id)
    sp.set_attribute("payment.id", str(payment_id or ""))
    sp.set_attribute("refund.amount_inr", float(amount))
    sp.set_attribute("corridor", corridor)
    sp.add_event("REFUND_REQUIRED", {"booking.id": booking_id, "refund.amount_inr": float(amount)})
    sp.set_status(Status(StatusCode.ERROR, "REFUND_REQUIRED"))
    REFUND_REQUIRED.labels(corridor).inc(exemplar=telemetry.exemplar(keep=True))
    REFUND_REQUIRED_INR.labels(corridor).inc(float(amount), exemplar=telemetry.exemplar(keep=True))


# Pre-create the series at 0 so Prometheus has a baseline: a counter that first appears at 1
# makes increase()/rate() return nothing, and the very first REFUND_REQUIRED would not alert.
for _c in ("western", "central", "harbour"):
    REFUND_REQUIRED.labels(_c)
    REFUND_REQUIRED_INR.labels(_c)
    PAY_TO_TICKET.labels(_c)
    for _st in ("HELD", "CONFIRMED", "CANCELLED", "EXPIRED"):
        BOOKING_TRANSITIONS.labels(_c, _st)
    for _o in ("approved", "failed", "refund_required"):
        PAYMENT_ATTEMPTS.labels(_c, _o)
for _k in ("replay", "conflict", "key_reuse"):
    IDEMPOTENCY.labels(_k)
