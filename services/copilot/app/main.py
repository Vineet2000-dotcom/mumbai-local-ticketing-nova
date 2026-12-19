"""Rail Rakshak AI backend: POST /api/chat (LLM + mcp-grafana), GET /api/overview (live stats, no LLM)."""
import json
import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

_HERE = Path(__file__).resolve().parent.parent
load_dotenv(_HERE / ".env")                    # services/copilot/.env
load_dotenv(_HERE.parent.parent / ".env")      # repo-root .env (also read by docker compose); first value wins

from . import llm_obs  # noqa: E402
from .agent import NotConfigured, investigate  # noqa: E402
from .mcp_client import McpError, McpGrafana  # noqa: E402
from .tools import Tools  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
_env_file = Path(os.getenv("MCP_ENV_FILE", "../../.env.mcp"))
mcp = McpGrafana(_env_file if _env_file.is_absolute() else (ROOT / _env_file).resolve())
tools = Tools(mcp)

import logging
log = logging.getLogger("copilot")

app = FastAPI(title="Rail Rakshak AI backend", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:5173").split(","),
                   allow_methods=["GET", "POST"], allow_headers=["Content-Type"])


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    minutes: int = Field(default=15, ge=1, le=180)
    history: list[dict] = Field(default_factory=list, max_length=12)


llm_obs.init_series(os.getenv("OPENAI_MODEL", "gpt-6-luna"))


@app.get("/metrics")
def metrics():
    from fastapi.responses import Response
    from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/health")
def health():
    return {"status": "UP", "openai_configured": bool(os.getenv("OPENAI_API_KEY", "").strip())}


@app.post("/api/chat")
def chat(body: ChatIn):
    import time as _t
    t0 = _t.perf_counter()
    try:
        out = investigate(body.message, body.minutes, tools, body.history)
        llm_obs.INVESTIGATIONS.labels("ok").inc()
        return out
    except NotConfigured as exc:
        raise HTTPException(503, str(exc))
    except McpError as exc:
        raise HTTPException(502, f"Grafana MCP unavailable: {exc}")
    except Exception as exc:  # model/API errors: surface a short message, never the key
        log.exception("investigation failed")
        kind = type(exc).__name__
        hint = {"APIConnectionError": "could not reach OpenAI (network). Try again.",
                "APITimeoutError": "OpenAI timed out. Try again.",
                "RateLimitError": "OpenAI rate limit hit. Wait a few seconds and retry."}.get(kind, "see backend log")
        raise HTTPException(502, f"investigation failed ({kind}): {hint}")
    finally:
        llm_obs.INVESTIGATION_SECONDS.observe(_t.perf_counter() - t0)


def _scalar(expr: str) -> float | None:
    try:
        data = json.loads(tools.prometheus_query(expr, 0)).get("data", [])
        return float(data[0]["value"][1]) if data else 0.0
    except Exception:
        return None


@app.get("/api/overview")
def overview():
    """Header tiles + service topology straight from Prometheus/Grafana (no model involved)."""
    def fmt(v, unit=""):
        return "n/a" if v is None or v != v else (f"₹{v:,.0f}" if unit == "inr" else
                                        f"{v:.1f}s" if unit == "s" else f"{v:,.0f}")
    stats = [
        {"label": "Bookings confirmed (15m)", "value": fmt(_scalar('sum(increase(booking_transitions_total{status="CONFIRMED"}[15m]))'))},
        {"label": "Gateway p95 (5m)", "value": fmt(_scalar('histogram_quantile(0.95, sum by (le) (rate(gateway_call_seconds_bucket[5m])))'), "s")},
        {"label": "₹ in limbo (1h)", "value": fmt(_scalar("sum(increase(refund_required_inr_total[1h]))"), "inr")},
        {"label": "₹ unknown state (15m)", "value": fmt(_scalar('sum(increase(payment_amount_inr_total{outcome="gateway_unavailable"}[15m]))'), "inr")},
    ]
    services = []
    try:
        for r in json.loads(tools.prometheus_query('up{job="mumbai-local-services"}', 0)).get("data", []):
            services.append({"name": r["metric"].get("service", "?"),
                             "status": "Healthy" if r["value"][1] == "1" else "Down"})
    except Exception:
        pass
    return {"stats": stats, "services": sorted(services, key=lambda s: s["name"])}
