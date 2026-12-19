"""Generate the provisioned Grafana dashboards (observability/grafana/dashboards/*.json).

Run:  python scripts/gen_dashboards.py
Colors: dataviz reference palette, DARK column, categorical slots in fixed order.
One y-axis per panel (no dual axis). Status colors only on threshold tiles, with a text value.
"""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "observability" / "grafana" / "dashboards"
OUT.mkdir(parents=True, exist_ok=True)

BLUE, ORANGE, AQUA, MAGENTA, VIOLET = "#338ced", "#e76624", "#00a888", "#e24d8b", "#9887ef"
PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}
TEMPO = {"type": "tempo", "uid": "tempo"}
GOOD, WARN, BAD = "#0aac23", "#d28e05", "#eb6263"

_id = 0


def _next():
    global _id
    _id += 1
    return _id


def _overrides(colors):
    return [{"matcher": {"id": "byName", "options": name},
             "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": c}}]}
            for name, c in colors.items()]


def ts(title, targets, x, y, w=12, h=8, unit="short", colors=None, exemplar=False,
       stack=False, desc="", minv=None):
    tg = [{"refId": chr(65 + i), "datasource": PROM, "expr": e, "legendFormat": lg,
           "exemplar": exemplar} for i, (e, lg) in enumerate(targets)]
    custom = {"lineWidth": 2, "fillOpacity": 18 if stack else 0, "showPoints": "never",
              "spanNulls": False, "axisSoftMin": 0}
    if stack:
        custom["stacking"] = {"mode": "normal", "group": "A"}
    return {"id": _next(), "type": "timeseries", "title": title, "description": desc,
            "datasource": PROM, "gridPos": {"x": x, "y": y, "w": w, "h": h}, "targets": tg,
            "fieldConfig": {"defaults": {"unit": unit, "custom": custom,
                                         **({"min": minv} if minv is not None else {})},
                            "overrides": _overrides(colors or {})},
            "options": {"legend": {"displayMode": "table", "placement": "bottom",
                                   "calcs": ["lastNotNull", "max"]},
                        "tooltip": {"mode": "multi", "sort": "desc"}}}


def stat(title, expr, x, y, w=6, h=4, unit="short", steps=None, desc="", decimals=None):
    steps = steps or [{"color": BLUE, "value": None}]
    d = {"unit": unit, "thresholds": {"mode": "absolute", "steps": steps},
         "color": {"mode": "thresholds"}}
    if decimals is not None:
        d["decimals"] = decimals
    return {"id": _next(), "type": "stat", "title": title, "description": desc,
            "datasource": PROM, "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "targets": [{"refId": "A", "datasource": PROM, "expr": f"({expr}) or vector(0)", "instant": True}],
            "fieldConfig": {"defaults": d, "overrides": []},
            "options": {"colorMode": "background", "graphMode": "none", "textMode": "value",
                        "reduceOptions": {"calcs": ["lastNotNull"]}}}


def bars(title, expr, legend, x, y, w=12, h=8, unit="short", color=BLUE, desc=""):
    return {"id": _next(), "type": "bargauge", "title": title, "description": desc,
            "datasource": PROM, "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "targets": [{"refId": "A", "datasource": PROM, "expr": expr, "legendFormat": legend,
                         "instant": True}],
            "fieldConfig": {"defaults": {"unit": unit, "min": 0,
                                         "color": {"mode": "fixed", "fixedColor": color}},
                            "overrides": []},
            "options": {"orientation": "horizontal", "displayMode": "basic",
                        "showUnfilled": True, "reduceOptions": {"calcs": ["lastNotNull"]}}}


def logs(title, expr, x, y, w=24, h=9, desc=""):
    return {"id": _next(), "type": "logs", "title": title, "description": desc,
            "datasource": LOKI, "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "targets": [{"refId": "A", "datasource": LOKI, "expr": expr, "queryType": "range"}],
            "options": {"showTime": True, "wrapLogMessage": True, "enableLogDetails": True,
                        "sortOrder": "Descending", "dedupStrategy": "none"}}


def traces(title, q, x, y, w=24, h=9, desc=""):
    return {"id": _next(), "type": "table", "title": title, "description": desc,
            "datasource": TEMPO, "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "targets": [{"refId": "A", "datasource": TEMPO, "queryType": "traceql", "query": q,
                         "tableType": "traces", "limit": 50}],
            "fieldConfig": {"defaults": {}, "overrides": []}, "options": {}}


def row(title, y):
    return {"id": _next(), "type": "row", "title": title, "collapsed": False,
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}


def dash(uid, title, panels, tags=None, desc=""):
    return {"uid": uid, "title": title, "description": desc, "tags": ["mumbai-local"] + (tags or []),
            "schemaVersion": 39, "version": 1, "editable": True, "timezone": "browser",
            "refresh": "10s", "time": {"from": "now-30m", "to": "now"},
            "graphTooltip": 1, "panels": panels, "templating": {"list": []},
            "annotations": {"list": []},
            "links": [{"title": "Booking journey", "type": "link", "url": "/d/ml-journey"},
                      {"title": "Payment & gateway", "type": "link", "url": "/d/ml-payment"},
                      {"title": "Money at risk", "type": "link", "url": "/d/ml-risk"},
                      {"title": "SLO burn", "type": "link", "url": "/d/ml-slo"}]}


def save(d):
    (OUT / f"{d['uid']}.json").write_text(json.dumps(d, indent=1), encoding="utf-8")
    print("wrote", d["uid"])


STATES = {"HELD": BLUE, "CONFIRMED": AQUA, "CANCELLED": VIOLET, "EXPIRED": ORANGE}
CORR = {"western": BLUE, "central": ORANGE, "harbour": AQUA}
PAY = '/api/v1/bookings/{booking_id}/pay'

# ----------------------------------------------------------------- 1. booking journey
save(dash("ml-journey", "Mumbai Local - Booking journey", [
    stat("Bookings created (range)", 'sum(increase(booking_transitions_total{status="HELD"}[$__range]))', 0, 0),
    stat("Confirmed (range)", 'sum(increase(booking_transitions_total{status="CONFIRMED"}[$__range]))', 6, 0),
    stat("Completion rate", 'sum(increase(booking_transitions_total{status="CONFIRMED"}[$__range])) / clamp_min(sum(increase(booking_transitions_total{status="HELD"}[$__range])), 1)', 12, 0,
         unit="percentunit", steps=[{"color": BAD, "value": None}, {"color": WARN, "value": 0.8}, {"color": GOOD, "value": 0.95}],
         desc="CONFIRMED / HELD. Red < 80%, amber < 95%."),
    stat("Expired holds (range)", 'sum(increase(booking_transitions_total{status="EXPIRED"}[$__range]))', 18, 0,
         steps=[{"color": BLUE, "value": None}, {"color": WARN, "value": 5}, {"color": BAD, "value": 20}]),
    ts("Booking funnel - state transitions / min", [(f'sum by (status) (rate(booking_transitions_total[1m])) * 60', "{{status}}")],
       0, 4, colors=STATES, stack=True, desc="Each booking enters HELD, then CONFIRMED / CANCELLED / EXPIRED."),
    bars("Funnel by corridor - confirmed vs held (range)",
         'sum by (corridor) (increase(booking_transitions_total{status="CONFIRMED"}[$__range])) / clamp_min(sum by (corridor) (increase(booking_transitions_total{status="HELD"}[$__range])), 1)',
         "{{corridor}}", 12, 4, unit="percentunit", desc="Completion rate per line: western / central / harbour."),
    ts("Business rejections / min by error_code", [('sum by (error_code) (rate(booking_rejections_total[1m])) * 60', "{{error_code}}")],
       0, 12, stack=True, desc="409 SEAT_UNAVAILABLE storms, HOLD_EXPIRED, 422 key reuse, 503 dependencies."),
    ts("Transitions / min by corridor", [('sum by (corridor) (rate(booking_transitions_total{status="HELD"}[1m])) * 60', "{{corridor}}")],
       12, 12, colors=CORR),
    ts("Notification outcomes / min", [('sum by (result) (rate(notifications_total[1m])) * 60', "{{result}}")],
       0, 20, colors={"recorded": AQUA, "dropped": ORANGE, "rejected": VIOLET},
       desc="'dropped' = injected 503s from the notification degradation hook."),
    ts("Dependency calls from booking / min by result", [('sum by (target, result) (rate(dependency_calls_total[1m])) * 60', "{{target}} {{result}}")],
       12, 20),
], tags=["journey"], desc="Hold -> pay -> ticket funnel, per corridor."))

# ----------------------------------------------------------------- 2. payment & gateway
save(dash("ml-payment", "Mumbai Local - Payment & gateway", [
    stat("Payment success rate (5m)", 'sum(rate(payment_outcomes_total{outcome="approved"}[5m])) / clamp_min(sum(rate(payment_outcomes_total{outcome=~"approved|gateway_unavailable"}[5m])), 0.0001)', 0, 0,
         unit="percentunit", steps=[{"color": BAD, "value": None}, {"color": WARN, "value": 0.9}, {"color": GOOD, "value": 0.98}]),
    stat("Gateway p95 (5m)", 'histogram_quantile(0.95, sum by (le) (rate(gateway_call_seconds_bucket[5m])))', 6, 0, unit="s",
         steps=[{"color": GOOD, "value": None}, {"color": WARN, "value": 1}, {"color": BAD, "value": 3}]),
    stat("Gateway errors / min", 'sum(rate(gateway_calls_total{result!="ok"}[1m])) * 60', 12, 0,
         steps=[{"color": GOOD, "value": None}, {"color": WARN, "value": 1}, {"color": BAD, "value": 10}]),
    stat("Idempotent replays (range)", 'sum(increase(idempotency_events_total{kind="replay"}[$__range]))', 18, 0),
    ts("Gateway latency p50 / p95 / p99  (click exemplar -> trace)",
       [('histogram_quantile(0.50, sum by (le) (rate(gateway_call_seconds_bucket[1m])))', "p50"),
        ('histogram_quantile(0.95, sum by (le) (rate(gateway_call_seconds_bucket[1m])))', "p95"),
        ('histogram_quantile(0.99, sum by (le) (rate(gateway_call_seconds_bucket[1m])))', "p99")],
       0, 4, unit="s", colors={"p50": BLUE, "p95": ORANGE, "p99": MAGENTA}, exemplar=True,
       desc="Exemplar dots carry trace_id and open the Tempo waterfall."),
    ts("Gateway calls / min by result", [('sum by (result) (rate(gateway_calls_total[1m])) * 60', "{{result}}")],
       12, 4, colors={"ok": AQUA, "timeout": ORANGE, "http_5xx": MAGENTA, "error": VIOLET}, stack=True),
    ts("Payment outcomes / min", [('sum by (outcome) (rate(payment_outcomes_total[1m])) * 60', "{{outcome}}")],
       0, 12, stack=True, desc="approved, replay, gateway_unavailable, in_progress_409, key_reuse_422."),
    ts("Idempotent replays vs 409 / 422 conflicts / min", [('sum by (kind) (rate(idempotency_events_total[1m])) * 60', "{{kind}}")],
       12, 12, colors={"replay": AQUA, "conflict": ORANGE, "key_reuse": MAGENTA},
       desc="BR4: replay = same key & body (fine). conflict = 409. key_reuse = 422."),
    ts("HTTP p95 latency by service  (exemplars)", [('histogram_quantile(0.95, sum by (le, service) (rate(http_request_duration_seconds_bucket[1m])))', "{{service}}")],
       0, 20, unit="s", exemplar=True),
    ts("HTTP 5xx / min by service", [('sum by (service) (rate(http_requests_total{status=~"5.."}[1m])) * 60', "{{service}}")],
       12, 20, stack=True),
    traces("Slow or failed payment traces (Tempo)", '{ resource.service.name = "payment-service" && (status = error || duration > 1s) }', 0, 28),
], tags=["payment"], desc="Gateway latency & failures, BR4 idempotency signals."))

# ----------------------------------------------------------------- 3. money at risk
save(dash("ml-risk", "Mumbai Local - Rupees at risk (paid, no ticket)", [
    stat("INR in limbo (range)", 'sum(increase(refund_required_inr_total[$__range]))', 0, 0, w=6, h=5, unit="currencyINR",
         steps=[{"color": GOOD, "value": None}, {"color": BAD, "value": 0.01}],
         desc="Money taken by the gateway where the seat hold had already expired. Any value > 0 needs a refund."),
    stat("REFUND_REQUIRED bookings (range)", 'sum(increase(refund_required_total[$__range]))', 6, 0, w=6, h=5,
         steps=[{"color": GOOD, "value": None}, {"color": BAD, "value": 1}]),
    stat("INR in unknown payment state (range)", 'sum(increase(payment_amount_inr_total{outcome="gateway_unavailable"}[$__range]))', 12, 0, w=6, h=5, unit="currencyINR",
         steps=[{"color": GOOD, "value": None}, {"color": WARN, "value": 1}, {"color": BAD, "value": 500}],
         desc="Gateway timed out or errored, so the payment service recorded a failure. A slow gateway can still approve the charge later: this money may have left the commuter's account with no ticket. Reconcile against the gateway."),
    stat("Hold expiries (range)", 'sum(increase(seat_holds_expired_total[$__range]))', 18, 0, w=6, h=5,
         steps=[{"color": BLUE, "value": None}, {"color": WARN, "value": 10}, {"color": BAD, "value": 30}]),
    ts("INR in limbo per hour, by corridor", [('sum by (corridor) (increase(refund_required_inr_total[1h]))', "{{corridor}}")],
       0, 5, unit="currencyINR", colors=CORR, exemplar=True),
    ts("Hold expiries / min by corridor  vs  confirm rejections",
       [('sum by (corridor) (rate(seat_holds_expired_total[1m])) * 60', "expired {{corridor}}"),
        ('(sum(rate(seat_operations_total{operation="confirm",result="HOLD_EXPIRED"}[1m])) * 60) or vector(0)', "confirm HOLD_EXPIRED")],
       12, 5, colors={"confirm HOLD_EXPIRED": MAGENTA, "expired western": BLUE, "expired central": ORANGE, "expired harbour": AQUA}),
    traces("Paid-without-ticket traces (Tempo: refund.required = true)", '{ span.refund.required = "true" }', 0, 13, h=8,
           desc="Every trace carrying REFUND_REQUIRED is kept at 100% by tail sampling."),
    logs("REFUND_REQUIRED log lines (Loki) - bookingId + paymentId, emails masked",
         '{service_name="booking-service"} |= "REFUND_REQUIRED"', 0, 21, h=9),
    traces("Hold-expiry spans linked to originating booking (seat.hold_expired)", '{ name = "seat.hold_expired" }', 0, 30, h=8,
           desc="Each span carries booking.id and a span link to the hold trace."),
], tags=["risk"], desc="Silent limbo transactions: money taken, seat gone."))

# ----------------------------------------------------------------- 4. SLO burn
SLO = 0.99
BUDGET = 1 - SLO


def ratio(window):
    good = f'sum(rate(http_requests_total{{service="booking-service",route="{PAY}",status=~"2.."}}[{window}]))'
    tot = f'clamp_min(sum(rate(http_requests_total{{service="booking-service",route="{PAY}"}}[{window}])), 0.0001)'
    return f'(1 - {good} / {tot})'


def burn(window):
    return f'{ratio(window)} / {BUDGET}'


save(dash("ml-slo", "Mumbai Local - SLO burn rate", [
    stat("Pay success SLI (5m)", f'1 - {ratio("5m")}', 0, 0, unit="percentunit", decimals=2,
         steps=[{"color": BAD, "value": None}, {"color": WARN, "value": 0.95}, {"color": GOOD, "value": 0.99}],
         desc="Share of POST /pay answered 2xx. SLO 99%."),
    stat("Burn rate 5m", burn("5m"), 6, 0, decimals=1, unit="none",
         steps=[{"color": GOOD, "value": None}, {"color": WARN, "value": 6}, {"color": BAD, "value": 14.4}],
         desc="1.0 = spending the error budget exactly at the SLO rate. 14.4 = budget gone in ~2 days at a 30-day window."),
    stat("Burn rate 1h", burn("1h"), 12, 0, decimals=1, unit="none",
         steps=[{"color": GOOD, "value": None}, {"color": WARN, "value": 3}, {"color": BAD, "value": 6}]),
    stat("Pay-to-ticket within 3s (5m)",
         'sum(rate(pay_to_ticket_seconds_bucket{le="3.0"}[5m])) / clamp_min(sum(rate(pay_to_ticket_seconds_count[5m])), 0.0001)',
         18, 0, unit="percentunit", decimals=1,
         steps=[{"color": BAD, "value": None}, {"color": WARN, "value": 0.9}, {"color": GOOD, "value": 0.95}]),
    ts("Error-budget burn rate (multi-window)", [(burn("5m"), "5m"), (burn("1h"), "1h")], 0, 4,
       colors={"5m": ORANGE, "1h": BLUE}, minv=0,
       desc="Page when 5m AND 1h both exceed 14.4. Ticket when 1h exceeds 6."),
    ts("Pay-to-ticket latency p50 / p95", [
        ('histogram_quantile(0.5, sum by (le) (rate(pay_to_ticket_seconds_bucket[5m])))', "p50"),
        ('histogram_quantile(0.95, sum by (le) (rate(pay_to_ticket_seconds_bucket[5m])))', "p95")],
       12, 4, unit="s", colors={"p50": BLUE, "p95": ORANGE}, exemplar=True),
    ts("Telemetry savings - spans accepted vs sent by the collector / min",
       [('sum(rate(otelcol_receiver_accepted_spans[1m])) * 60', "accepted"),
        ('sum(rate(otelcol_exporter_sent_spans[1m])) * 60', "sent to Tempo")],
       0, 12, colors={"accepted": VIOLET, "sent to Tempo": AQUA},
       desc="Gap = /health probes dropped + routine 2xx traces sampled out. Errors, slow calls and REFUND_REQUIRED are always kept."),
    ts("Telemetry savings - log records accepted vs sent / min",
       [('sum(rate(otelcol_receiver_accepted_log_records[1m])) * 60', "accepted"),
        ('sum(rate(otelcol_exporter_sent_log_records[1m])) * 60', "sent to Loki")],
       12, 12, colors={"accepted": VIOLET, "sent to Loki": AQUA}),
], tags=["slo"], desc="Booking success SLO (99%) and pay-to-ticket SLO."))


# --- LLM observability: the four numbers for every LLM call (latency, errors, tokens, cost) -------------------
LLM = 'model=~"$model"'
_llm = dash("ml-llm", "Rail Rakshak AI - LLM calls (latency, errors, tokens, cost)", [
    stat("LLM calls (range)", f'sum(increase(llm_calls_total{{{LLM}}}[$__range]))', 0, 0, unit="none", decimals=0),
    stat("Error rate (range)",
         f'sum(increase(llm_calls_total{{{LLM},result!="ok"}}[$__range])) / clamp_min(sum(increase(llm_calls_total{{{LLM}}}[$__range])), 1)',
         6, 0, unit="percentunit", decimals=1,
         steps=[{"color": GOOD, "value": None}, {"color": WARN, "value": 0.02}, {"color": BAD, "value": 0.1}]),
    stat("Tokens (range)", f'sum(increase(llm_tokens_total{{{LLM},direction=~"input|output"}}[$__range]))', 12, 0,
         unit="short", decimals=0, desc="Input + output. Reasoning tokens are already inside output."),
    stat("Cost USD (range)", f'sum(increase(llm_cost_usd_total{{{LLM}}}[$__range]))', 18, 0, unit="currencyUSD", decimals=4,
         desc="Tokens x price per model. Set LLM_PRICE_INPUT_PER_1M_USD and LLM_PRICE_OUTPUT_PER_1M_USD in services/copilot/.env; 0 = not configured."),
    ts("1. Latency p50 / p95 per LLM call",
       [(f'histogram_quantile(0.5, sum by (le) (rate(llm_call_seconds_bucket{{{LLM}}}[5m])))', "p50"),
        (f'histogram_quantile(0.95, sum by (le) (rate(llm_call_seconds_bucket{{{LLM}}}[5m])))', "p95")],
       0, 4, unit="s", colors={"p50": BLUE, "p95": ORANGE},
       desc="Non-streaming calls, so this is full response time. Time-to-first-token needs streaming."),
    ts("2. Errors by type / min",
       [(f'sum by (result) (rate(llm_calls_total{{{LLM},result!="ok"}}[5m])) * 60', "{{result}}")],
       12, 4, stack=True, desc="rate_limit, timeout, connection, forbidden (no model access), auth, bad_request, error."),
    ts("3. Tokens / min (input vs output)",
       [(f'sum by (direction) (rate(llm_tokens_total{{{LLM},direction=~"input|output"}}[5m])) * 60', "{{direction}}")],
       0, 12, colors={"input": VIOLET, "output": AQUA}, stack=True),
    ts("4. Cost USD (cumulative in range)",
       [(f'sum(increase(llm_cost_usd_total{{{LLM}}}[$__range]))', "spend")], 12, 12, unit="currencyUSD",
       colors={"spend": MAGENTA}),
    ts("Investigation latency p95 (question to answer)",
       [('histogram_quantile(0.95, sum by (le) (rate(copilot_investigation_seconds_bucket[10m])))', "p95")],
       0, 20, unit="s", colors={"p95": BLUE}),
    ts("Grafana tool calls by tool / min",
       [('sum by (tool) (rate(copilot_tool_calls_total[5m])) * 60', "{{tool}}")], 12, 20, stack=True,
       desc="What the model queried while investigating: Prometheus, Loki, Tempo, alerts."),
], tags=["llm"], desc="The four numbers for every LLM call, for the Rail Rakshak AI copilot.")
_llm["templating"]["list"] = [{"name": "model", "type": "query", "datasource": PROM, "label": "Model",
    "query": {"query": "label_values(llm_calls_total, model)", "refId": "m"}, "refresh": 2,
    "includeAll": True, "multi": True, "allValue": ".+", "current": {"text": "All", "value": "$__all"}}]
_llm["links"].append({"title": "LLM calls", "type": "link", "url": "/d/ml-llm"})
save(_llm)
