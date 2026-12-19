
"""Fake payment gateway for the Mumbai Local Observability Hackathon."""

import asyncio
import logging
import os
import random
import sys

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from prometheus_client import Counter
from pythonjsonlogger import jsonlogger

SERVICE_NAME = "mock-gateway"

log = logging.getLogger(SERVICE_NAME)
_handler = logging.StreamHandler(sys.stdout)
_handler.setFormatter(jsonlogger.JsonFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
log.handlers = [_handler]
log.setLevel(logging.INFO)
log.propagate = False

app = FastAPI(title="Mock Payment Gateway", version="1.1.0")

state = {"mode": "ok"}

# Configurable fault-injection settings
FLAKY_FAILURE_RATE = float(os.getenv("FLAKY_FAILURE_RATE", "0.27"))
FLAKY_SPIKE_MIN = float(os.getenv("FLAKY_SPIKE_MIN", "2"))
FLAKY_SPIKE_MAX = float(os.getenv("FLAKY_SPIKE_MAX", "6"))

LIMBO_DELAY_SECONDS = float(os.getenv("LIMBO_DELAY_SECONDS", "3.5"))

MYSTERY_FAILURE_RATE = float(os.getenv("MYSTERY_FAILURE_RATE", "0.15"))
MYSTERY_DELAY_MIN = float(os.getenv("MYSTERY_DELAY_MIN", "1.5"))
MYSTERY_DELAY_MAX = float(os.getenv("MYSTERY_DELAY_MAX", "4.5"))


GATEWAY_RESPONSES = Counter(
    "mock_gateway_responses_total", "Mock gateway charge responses by fault mode and result",
    ["mode", "result"])   # result: approved | failed


class Charge(BaseModel):
    bookingId: str
    amount: float


class Mode(BaseModel):
    mode: str


def gateway_error(code: str, message: str):
    GATEWAY_RESPONSES.labels(state["mode"], "failed").inc()
    log.warning("gateway failure: %s", code, extra={"gatewayMode": state["mode"]})
    return JSONResponse(
        status_code=503,
        content={
            "code": code,
            "message": message,
            "correlationId": "-"
        }
    )


@app.get("/health")
def health():
    return {
        "status": "UP",
        "service": "mock-gateway",
        "mode": state["mode"]
    }


@app.post("/charge")
async def charge(body: Charge):
    mode = state["mode"]
    from opentelemetry import trace
    trace.get_current_span().set_attributes({"gateway.mode": mode, "booking.id": body.bookingId,
                                             "payment.amount_inr": body.amount})

    # Existing failure modes
    if mode == "down":
        return gateway_error("GATEWAY_DOWN", "Gateway is down")

    if mode == "slow":
        await asyncio.sleep(10)

    # Intermittent failures and random tail latency
    elif mode == "flaky":
        if random.random() < FLAKY_FAILURE_RATE:
            return gateway_error(
                "GATEWAY_INTERMITTENT_FAILURE",
                "Temporary gateway failure"
            )

        if random.random() < 0.30:
            await asyncio.sleep(
                random.uniform(FLAKY_SPIKE_MIN, FLAKY_SPIKE_MAX)
            )

    # Gateway approves only after the booking hold may have expired.
    # This intentionally creates a delayed-approval scenario.
    elif mode == "limbo":
        await asyncio.sleep(LIMBO_DELAY_SECONDS)

    # Combined hidden fault: intermittent 503 + random latency.
    elif mode == "mystery":
        await asyncio.sleep(
            random.uniform(MYSTERY_DELAY_MIN, MYSTERY_DELAY_MAX)
        )

        if random.random() < MYSTERY_FAILURE_RATE:
            return gateway_error(
                "MYSTERY_GATEWAY_FAILURE",
                "Unexpected payment gateway response"
            )

    GATEWAY_RESPONSES.labels(mode, "approved").inc()
    log.info("gateway approved", extra={"gatewayMode": mode, "bookingId": body.bookingId})
    return {
        "status": "APPROVED",
        "bookingId": body.bookingId,
        "amount": body.amount
    }


@app.post("/admin/mode")
def set_mode(body: Mode):
    allowed_modes = (
        "ok",
        "down",
        "slow",
        "flaky",
        "limbo",
        "mystery"
    )

    if body.mode not in allowed_modes:
        return JSONResponse(
            status_code=400,
            content={
                "code": "VALIDATION_ERROR",
                "message": f"mode must be one of: {', '.join(allowed_modes)}",
                "correlationId": "-"
            }
        )

    log.warning("gateway mode changed", extra={"gatewayMode": body.mode, "previous": state["mode"]})
    state["mode"] = body.mode
    return {"mode": state["mode"]}


# Observability: traces, /metrics, PII masking, log<->trace ids (see app/telemetry.py).
from . import telemetry  # noqa: E402

telemetry.init(SERVICE_NAME, app, log)
