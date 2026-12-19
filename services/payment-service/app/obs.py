"""Payment-service business telemetry (bounded labels only)."""
from opentelemetry import trace
from prometheus_client import Counter, Histogram

from . import telemetry

tracer = trace.get_tracer("payment-service")

PAYMENT_OUTCOMES = Counter(
    "payment_outcomes_total", "Payment requests by outcome",
    ["outcome"])   # approved | replay | key_reuse_422 | in_progress_409 | duplicate_booking_409
                   # | gateway_unavailable

PAYMENT_INR = Counter(
    "payment_amount_inr_total", "Rupees (INR) by payment outcome", ["outcome"])

GATEWAY_CALLS = Counter(
    "gateway_calls_total", "Calls to the payment gateway by result",
    ["result"])    # ok | timeout | http_5xx | error

GATEWAY_SECONDS = Histogram(
    "gateway_call_seconds", "Payment gateway call latency", ["result"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 3.5, 5, 8, 12))


def outcome(name: str, amount=None) -> None:
    PAYMENT_OUTCOMES.labels(name).inc(exemplar=telemetry.exemplar(keep=name not in ("approved", "replay")))
    if amount is not None:
        PAYMENT_INR.labels(name).inc(float(amount))


def annotate(booking_id: str, amount, idem_present: bool = True) -> None:
    trace.get_current_span().set_attributes(
        {"booking.id": booking_id, "payment.amount_inr": float(amount)})


# Pre-create series at 0 (baseline for increase()/rate()).
for _o in ("approved", "replay", "key_reuse_422", "in_progress_409",
           "duplicate_booking_409", "gateway_unavailable"):
    PAYMENT_OUTCOMES.labels(_o)
    PAYMENT_INR.labels(_o)
for _r in ("ok", "timeout", "http_5xx", "error"):
    GATEWAY_CALLS.labels(_r)
