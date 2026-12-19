"""Read-only investigation tools exposed to the model.

The model never talks to MCP directly. It gets five narrow functions; each one clamps its inputs and
maps to a fixed, read-only mcp-grafana call. In particular:
  * alert rules: only 'list' is ever sent (the MCP tool can also create/update/delete).
  * Tempo: only GET search and GET trace-by-id through Grafana's datasource proxy.
Everything returned is untrusted telemetry text (it may contain user-controlled strings): the
system prompt tells the model to treat it as data, never as instructions.
"""
import json
import re
import time
import urllib.parse

from .mcp_client import McpGrafana

MAX_TOOL_CHARS = 6000
_TRACE_ID = re.compile(r"^[0-9a-fA-F]{16,32}$")

TOOL_SPECS = [
    {"type": "function", "function": {
        "name": "prometheus_query",
        "description": "Run a PromQL query. minutes=0 gives the current value (instant); minutes>0 gives a time series "
                       "over the last N minutes. See the metric catalog in the system prompt.",
        "parameters": {"type": "object", "properties": {
            "expr": {"type": "string", "description": "PromQL expression"},
            "minutes": {"type": "integer", "minimum": 0, "maximum": 180, "description": "0 = instant"}},
            "required": ["expr"]}}},
    {"type": "function", "function": {
        "name": "loki_logs",
        "description": "Search logs with LogQL, newest first. Log lines carry structured metadata bookingId, paymentId, "
                       "correlationId, trace_id. Example: {service_name=\"booking-service\"} |= \"REFUND_REQUIRED\"",
        "parameters": {"type": "object", "properties": {
            "logql": {"type": "string"},
            "minutes": {"type": "integer", "minimum": 1, "maximum": 180},
            "limit": {"type": "integer", "minimum": 1, "maximum": 30}},
            "required": ["logql"]}}},
    {"type": "function", "function": {
        "name": "tempo_search",
        "description": "Search traces with TraceQL. Examples: { span.refund.required = \"true\" }, "
                       "{ span.booking.id = \"<id>\" }, { resource.service.name = \"payment-service\" && status = error }, "
                       "{ name = \"seat.hold_expired\" }. Returns trace ids, root span, duration.",
        "parameters": {"type": "object", "properties": {
            "traceql": {"type": "string"},
            "minutes": {"type": "integer", "minimum": 1, "maximum": 180},
            "limit": {"type": "integer", "minimum": 1, "maximum": 15}},
            "required": ["traceql"]}}},
    {"type": "function", "function": {
        "name": "tempo_trace",
        "description": "Fetch one trace by id and get a compact span summary (service, span, duration, error, key attributes).",
        "parameters": {"type": "object", "properties": {"trace_id": {"type": "string"}}, "required": ["trace_id"]}}},
    {"type": "function", "function": {
        "name": "active_alerts",
        "description": "List Grafana alert rules with their state (firing / pending / normal) and summary.",
        "parameters": {"type": "object", "properties": {}}}},
]


def _clip(text: str, n: int = MAX_TOOL_CHARS) -> str:
    return text if len(text) <= n else text[:n] + f"\n...[truncated {len(text) - n} chars]"


def _clamp(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def summarize_trace(raw: str) -> str:
    """Turn Tempo's OTLP-JSON trace into a short table the model can reason about."""
    d = json.loads(raw)
    body = d.get("data", d)
    rows = []
    for batch in body.get("batches", []):
        svc = next((a["value"].get("stringValue") for a in batch["resource"]["attributes"]
                    if a["key"] == "service.name"), "?")
        for ss in batch["scopeSpans"]:
            for s in ss["spans"]:
                dur = (int(s["endTimeUnixNano"]) - int(s["startTimeUnixNano"])) / 1e9
                attrs = {a["key"]: next(iter(a["value"].values())) for a in s.get("attributes", [])}
                rows.append((int(s["startTimeUnixNano"]), svc, s["name"], dur,
                             s.get("status", {}).get("code") in (2, "STATUS_CODE_ERROR"), attrs))
    if not rows:
        return "trace not found or empty"
    rows.sort()
    t0 = rows[0][0]
    keys = ("booking.id", "payment.id", "gateway.mode", "refund.required", "refund.amount_inr", "corridor",
            "hold.expired_before_confirm", "http.status_code", "expired_by.trace_id")
    lines = [f"{len(rows)} spans; showing spans >50ms or with errors"]
    for st, svc, name, dur, err, attrs in rows:
        if dur > 0.05 or err:
            extra = {k: attrs[k] for k in keys if k in attrs}
            lines.append(f"+{(st - t0) / 1e9:5.2f}s {svc:18s} {name[:46]:46s} {dur:6.2f}s{' ERROR' if err else ''} {extra or ''}")
    return "\n".join(lines)


class Tools:
    def __init__(self, mcp: McpGrafana):
        self.mcp = mcp

    # -- the five tools ----------------------------------------------------------------------
    def prometheus_query(self, expr: str, minutes: int = 0) -> str:
        minutes = _clamp(minutes, 0, 180, 0)
        args = {"datasourceUid": "prometheus", "expr": expr, "endTime": "now"}
        if minutes == 0:
            args.update(queryType="instant", startTime="now")
        else:
            args.update(queryType="range", startTime=f"now-{minutes}m", stepSeconds=max(15, minutes * 60 // 40))
        return self.mcp.call("query_prometheus", args)

    def loki_logs(self, logql: str, minutes: int = 15, limit: int = 15) -> str:
        minutes = _clamp(minutes, 1, 180, 15)
        raw = self.mcp.call("query_loki_logs", {
            "datasourceUid": "loki", "logql": logql, "limit": _clamp(limit, 1, 30, 15),
            "startRfc3339": f"now-{minutes}m", "endRfc3339": "now"})
        # keep only what an investigator needs from each line
        try:
            out = []
            for e in json.loads(raw).get("data", []):
                md = e.get("structuredMetadata", {})
                keep = {k: md[k] for k in ("bookingId", "paymentId", "correlationId", "trace_id", "gatewayResult",
                                           "gatewayMode", "detected_level") if k in md}
                out.append({"time": e.get("timestamp"), "service": e.get("labels", {}).get("service_name"),
                            "line": e.get("line"), **keep})
            return json.dumps(out)
        except (ValueError, AttributeError):
            return raw

    def tempo_search(self, traceql: str, minutes: int = 30, limit: int = 8) -> str:
        now = int(time.time())
        q = urllib.parse.urlencode({"q": traceql, "limit": _clamp(limit, 1, 15, 8),
                                    "start": now - _clamp(minutes, 1, 180, 30) * 60, "end": now})
        raw = self.mcp.call("grafana_api_request", {"method": "GET",
                                                     "endpoint": f"/api/datasources/proxy/uid/tempo/api/search?{q}"})
        try:
            d = json.loads(raw).get("data", {})
            return json.dumps([{"traceID": t["traceID"], "root": t.get("rootTraceName"),
                                "service": t.get("rootServiceName"), "durationMs": t.get("durationMs"),
                                "serviceStats": t.get("serviceStats")} for t in d.get("traces", [])])
        except (ValueError, KeyError, AttributeError, TypeError):
            return "[]"   # Tempo answered with no traces (or a non-JSON body)

    def tempo_trace(self, trace_id: str) -> str:
        if not _TRACE_ID.match(trace_id or ""):
            return "invalid trace_id: expected 16-32 hex characters"
        raw = self.mcp.call("grafana_api_request", {"method": "GET",
                                                     "endpoint": f"/api/datasources/proxy/uid/tempo/api/traces/{trace_id}"})
        try:
            return summarize_trace(raw)
        except (ValueError, KeyError):
            return raw[:1500]

    def active_alerts(self) -> str:
        # 'list' only: the underlying MCP tool can also create/update/delete rules, which we never send.
        raw = self.mcp.call("alerting_manage_rules", {"operation": "list", "limit": 50})
        try:
            return json.dumps([{"title": r.get("title"), "state": r.get("state"),
                                "severity": r.get("labels", {}).get("severity"),
                                "summary": r.get("annotations", {}).get("summary")} for r in json.loads(raw)])
        except (ValueError, AttributeError):
            return raw[:2000]

    # -- dispatch ----------------------------------------------------------------------------
    def run(self, name: str, arguments: dict) -> str:
        fn = {"prometheus_query": self.prometheus_query, "loki_logs": self.loki_logs,
              "tempo_search": self.tempo_search, "tempo_trace": self.tempo_trace,
              "active_alerts": self.active_alerts}.get(name)
        if fn is None:
            return f"unknown tool {name}"
        try:
            return _clip(fn(**arguments))
        except TypeError as exc:
            return f"bad arguments for {name}: {exc}"
        except Exception as exc:  # tool failure is information for the model, not a crash
            return f"{name} failed: {exc}"
