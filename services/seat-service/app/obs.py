"""Seat-service business telemetry: bounded metrics, hold<->expiry trace links.

Labels: corridor (3 values), operation (3), result (fixed error codes). Never bookingId/seat.
"""
import functools
import inspect
import time
from collections import OrderedDict

from opentelemetry import trace
from opentelemetry.trace import Link, Status, StatusCode
from prometheus_client import Counter, Histogram

from . import telemetry
from .errors import AppError

tracer = trace.get_tracer("seat-service")

CORRIDORS = {1: "western", 2: "central", 3: "harbour"}


def corridor_of(event_id) -> str:
    return CORRIDORS.get(event_id, "other")


SEAT_OPERATIONS = Counter(
    "seat_operations_total", "Seat hold/confirm/release calls by result",
    ["corridor", "operation", "result"])   # result: ok | SEAT_UNAVAILABLE | HOLD_EXPIRED | ...

HOLDS_EXPIRED = Counter(
    "seat_holds_expired_total", "Holds released by the BR2 expiry sweep", ["corridor"])

EXPIRY_SWEEPS = Counter(
    "seat_expiry_sweeps_total", "Expiry sweeps run", ["result"])   # ok | released | error

EXPIRY_SWEEP_SECONDS = Histogram(
    "seat_expiry_sweep_seconds", "Duration of one expiry sweep (DB contention signal)",
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5))

# booking_id -> SpanContext of the request that held its seats (bounded LRU, in memory).
_HOLD_CONTEXTS: "OrderedDict[str, trace.SpanContext]" = OrderedDict()
# booking_id -> (trace_id, span_id) of the expiry sweep that released it (for confirm failures).
_EXPIRED_BY: "OrderedDict[str, tuple[str, str]]" = OrderedDict()
_MAX_TRACKED = 5000


def _remember(store: OrderedDict, key: str, value) -> None:
    store[key] = value
    store.move_to_end(key)
    while len(store) > _MAX_TRACKED:
        store.popitem(last=False)


def counted(operation: str):
    """Decorator for rules.hold/confirm/release: metrics + business span attributes."""
    def deco(fn):
        sig = inspect.signature(fn)

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            bound = sig.bind(*args, **kwargs).arguments
            booking_id, event_id = bound.get("booking_id"), bound.get("event_id")
            corridor = corridor_of(event_id)
            span = trace.get_current_span()
            span.set_attributes({"booking.id": str(booking_id), "booking.event_id": event_id,
                                 "seat.operation": operation, "corridor": corridor})
            try:
                result = fn(*args, **kwargs)
            except AppError as exc:
                SEAT_OPERATIONS.labels(corridor, operation, exc.code).inc(
                    exemplar=telemetry.exemplar(keep=True))
                if exc.code == "HOLD_EXPIRED":
                    # The root cause of REFUND_REQUIRED: say which sweep released the hold.
                    span.set_attribute("hold.expired_before_confirm", True)
                    by = _EXPIRED_BY.get(str(booking_id))
                    if by:
                        span.set_attribute("expired_by.trace_id", by[0])
                        span.set_attribute("expired_by.span_id", by[1])
                    span.add_event("HOLD_EXPIRED", {"booking.id": str(booking_id)})
                raise
            SEAT_OPERATIONS.labels(corridor, operation, "ok").inc()
            if operation == "hold":
                ctx = span.get_span_context()
                if ctx.is_valid:
                    _remember(_HOLD_CONTEXTS, str(booking_id), ctx)
            return result
        return wrapper
    return deco


def record_expiry(expiring: list[tuple[str, int]], released: int, started: float) -> None:
    """Called by rules.expire_holds after a sweep. Emits spans ONLY when something expired,
    so an idle 5-second job does not flood Tempo. Each expired booking gets its own span,
    LINKED to the trace that originally held the seats."""
    elapsed = time.perf_counter() - started
    EXPIRY_SWEEP_SECONDS.observe(elapsed)
    EXPIRY_SWEEPS.labels("released" if released else "ok").inc()
    if not expiring and not released:
        return
    per_corridor: dict[str, int] = {}
    for _, event_id in expiring:
        c = corridor_of(event_id)
        per_corridor[c] = per_corridor.get(c, 0) + 1
    for corridor, n in per_corridor.items():
        HOLDS_EXPIRED.labels(corridor).inc(n)

    with tracer.start_as_current_span(
            "seat.expiry_sweep",
            attributes={"expiry.released_count": released, "expiry.sweep_seconds": elapsed}) as sweep:
        sctx = sweep.get_span_context()
        for booking_id, event_id in expiring[:50]:          # cap per sweep
            links = []
            origin = _HOLD_CONTEXTS.get(booking_id)
            if origin is not None:
                links.append(Link(origin, {"link.kind": "hold_origin"}))
            with tracer.start_as_current_span(
                    "seat.hold_expired", links=links,
                    attributes={"booking.id": booking_id, "booking.event_id": event_id,
                                "corridor": corridor_of(event_id),
                                "hold.origin_trace_id": (format(origin.trace_id, "032x")
                                                         if origin else "unknown")}):
                pass
            _remember(_EXPIRED_BY, booking_id,
                      (format(sctx.trace_id, "032x"), format(sctx.span_id, "016x")))


def record_sweep_error(exc: Exception) -> None:
    EXPIRY_SWEEPS.labels("error").inc()
    with tracer.start_as_current_span("seat.expiry_sweep") as sp:
        sp.record_exception(exc)
        sp.set_status(Status(StatusCode.ERROR, type(exc).__name__))


# Pre-create series at 0 (baseline for increase()/rate(); see booking-service/app/obs.py).
for _c in ("western", "central", "harbour"):
    HOLDS_EXPIRED.labels(_c)
    for _op in ("hold", "confirm", "release"):
        SEAT_OPERATIONS.labels(_c, _op, "ok")
for _r in ("ok", "released", "error"):
    EXPIRY_SWEEPS.labels(_r)
