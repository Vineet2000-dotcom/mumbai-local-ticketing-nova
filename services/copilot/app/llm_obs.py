"""The four numbers for every LLM call: latency, errors, tokens, cost. Labels are bounded (model, result, tool)."""
import os
import time

from prometheus_client import Counter, Histogram

LLM_CALLS = Counter("llm_calls_total", "LLM calls by outcome", ["model", "result"])
LLM_SECONDS = Histogram("llm_call_seconds", "LLM call latency (non-streaming: full response time)", ["model"],
                        buckets=(0.5, 1, 2, 4, 8, 16, 30, 60, 120))
LLM_TOKENS = Counter("llm_tokens_total", "Tokens used", ["model", "direction"])   # direction: input|output|reasoning
LLM_COST = Counter("llm_cost_usd_total", "Estimated spend in USD (tokens x configured price)", ["model"])
INVESTIGATIONS = Counter("copilot_investigations_total", "Copilot questions answered", ["result"])
INVESTIGATION_SECONDS = Histogram("copilot_investigation_seconds", "End-to-end question latency",
                                  buckets=(5, 10, 20, 40, 80, 160, 300))
TOOL_CALLS = Counter("copilot_tool_calls_total", "Grafana tool calls made by the model", ["tool", "result"])


def _price(name: str) -> float:
    try:
        return float(os.getenv(name, "0"))
    except ValueError:
        return 0.0


def _result_of(exc: Exception) -> str:
    n = type(exc).__name__
    return {"RateLimitError": "rate_limit", "APITimeoutError": "timeout", "APIConnectionError": "connection",
            "PermissionDeniedError": "forbidden", "AuthenticationError": "auth",
            "BadRequestError": "bad_request"}.get(n, "error")


def observed_call(model: str, fn):
    """Run fn() (a client.responses.create call) and record all four numbers."""
    start = time.perf_counter()
    try:
        resp = fn()
    except Exception as exc:
        LLM_CALLS.labels(model, _result_of(exc)).inc()
        LLM_SECONDS.labels(model).observe(time.perf_counter() - start)
        raise
    LLM_SECONDS.labels(model).observe(time.perf_counter() - start)
    LLM_CALLS.labels(model, "ok").inc()
    u = getattr(resp, "usage", None)
    if u is not None:
        tin, tout = int(u.input_tokens or 0), int(u.output_tokens or 0)
        reasoning = int(getattr(getattr(u, "output_tokens_details", None), "reasoning_tokens", 0) or 0)
        LLM_TOKENS.labels(model, "input").inc(tin)
        LLM_TOKENS.labels(model, "output").inc(tout)          # output includes reasoning tokens
        LLM_TOKENS.labels(model, "reasoning").inc(reasoning)  # informational subset of output
        LLM_COST.labels(model).inc(tin / 1e6 * _price("LLM_PRICE_INPUT_PER_1M_USD")
                                   + tout / 1e6 * _price("LLM_PRICE_OUTPUT_PER_1M_USD"))
    return resp


def init_series(model: str) -> None:
    """Pre-create series at 0 so increase()/rate() have a baseline from the first call."""
    for r in ("ok", "rate_limit", "timeout", "connection", "forbidden", "auth", "bad_request", "error"):
        LLM_CALLS.labels(model, r)
    for d in ("input", "output", "reasoning"):
        LLM_TOKENS.labels(model, d)
    LLM_COST.labels(model)
    LLM_SECONDS.labels(model)
    for r in ("ok", "error"):
        INVESTIGATIONS.labels(r)
