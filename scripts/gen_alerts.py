"""Generate Grafana unified-alerting provisioning (observability/grafana/provisioning/alerting).

Run:  python scripts/gen_alerts.py
(JSON is valid YAML, so the output is written as .yml.)

Design:
  * The threshold AND the low-traffic guard live in the PromQL expression, joined with `and`.
    If traffic is too low the expression returns nothing -> NoData -> treated as OK (no noise).
  * Every alert links to the Tempo and Loki drill-downs and to the dashboard.
"""
import json
from pathlib import Path
from urllib.parse import quote

OUT = Path(__file__).resolve().parent.parent / "observability" / "grafana" / "provisioning" / "alerting"
OUT.mkdir(parents=True, exist_ok=True)
BASE = "http://localhost:3000"
PAY = "/api/v1/bookings/{booking_id}/pay"


def explore(ds_type, query, query_type=None):
    q = {"refId": "A", "datasource": {"type": ds_type, "uid": ds_type}, "expr" if ds_type == "loki" else "query": query}
    if query_type:
        q["queryType"] = query_type
    panes = {"a": {"datasource": ds_type, "queries": [q], "range": {"from": "now-1h", "to": "now"}}}
    return f"{BASE}/explore?schemaVersion=1&orgId=1&panes={quote(json.dumps(panes, separators=(',', ':')))}"


TEMPO_REFUND = explore("tempo", '{ span.refund.required = "true" }', "traceql")
TEMPO_ERRORS = explore("tempo", '{ status = error && resource.service.name =~ "payment-service|booking-service" }', "traceql")
TEMPO_EXPIRY = explore("tempo", '{ name = "seat.hold_expired" }', "traceql")
LOKI_REFUND = explore("loki", '{service_name="booking-service"} |= "REFUND_REQUIRED"')
LOKI_PAY = explore("loki", '{service_name=~"booking-service|payment-service|mock-gateway"} | detected_level=~"warn|error"')
LOKI_EXPIRY = explore("loki", '{service_name="seat-service"} |= "expiry job released"')


def rule(uid, title, expr, summary, desc, severity, links, dashboard, for_="0s"):
    return {
        "uid": uid, "title": title, "condition": "C", "for": for_,
        "noDataState": "OK", "execErrState": "OK", "isPaused": False,
        "data": [
            {"refId": "A", "relativeTimeRange": {"from": 600, "to": 0},
             "datasourceUid": "prometheus",
             "model": {"refId": "A", "expr": expr, "instant": True, "range": False,
                       "intervalMs": 1000, "maxDataPoints": 43200}},
            {"refId": "B", "relativeTimeRange": {"from": 600, "to": 0},
             "datasourceUid": "__expr__",
             "model": {"refId": "B", "type": "reduce", "expression": "A", "reducer": "max",
                       "settings": {"mode": "dropNN"}}},
            {"refId": "C", "relativeTimeRange": {"from": 600, "to": 0},
             "datasourceUid": "__expr__",
             "model": {"refId": "C", "type": "threshold", "expression": "B",
                       "conditions": [{"evaluator": {"type": "gt", "params": [0]}}]}},
        ],
        "labels": {"severity": severity, "team": "mumbai-local-sre"},
        "annotations": {
            "summary": summary, "description": desc,
            "dashboard": f"{BASE}/d/{dashboard}",
            **links,
        },
    }


def burn(window):
    good = f'sum(rate(http_requests_total{{service="booking-service",route="{PAY}",status=~"2.."}}[{window}]))'
    tot = f'sum(rate(http_requests_total{{service="booking-service",route="{PAY}"}}[{window}]))'
    return f'((1 - {good} / {tot}) / 0.01)'


GUARD_PAY = f'(sum(increase(http_requests_total{{service="booking-service",route="{PAY}"}}[5m])) >= 10)'

rules_money = [
    rule("ml-paid-no-ticket", "Paid without ticket (REFUND_REQUIRED)",
         "sum(refund_required_total) - (sum(refund_required_total offset 5m) or vector(0))",
         "Money taken but no ticket issued: {{ $values.B }} booking(s) in the last 5m",
         "The gateway approved a payment after the seat hold expired. Each case needs a refund. "
         "Open the Tempo trace for the bookingId, the failing hop (seat confirm) and the rupee amount.",
         "critical",
         {"tempo_traces": TEMPO_REFUND, "loki_logs": LOKI_REFUND}, "ml-risk"),
    rule("ml-hold-expiry-spike", "High hold-expiry spike",
         '(sum(increase(seat_holds_expired_total[5m])) > 20) and (sum(increase(booking_transitions_total{status="HELD"}[5m])) >= 20)',
         "{{ $values.B }} holds expired in 5m",
         "Commuters are leaving holds to lapse (slow payments, gateway latency, or UI drop-off). "
         "Guarded: only fires when at least 20 bookings were created in the same window.",
         "warning",
         {"tempo_traces": TEMPO_EXPIRY, "loki_logs": LOKI_EXPIRY}, "ml-journey", "2m"),
]

rules_slo = [
    rule("ml-pay-burn-fast", "Payment SLO fast burn (page)",
         f'({burn("5m")} > 14.4) and ({burn("1h")} > 14.4) and {GUARD_PAY}',
         "Payment error budget burning at {{ $values.B }}x (5m and 1h both > 14.4)",
         "POST /pay success is below the 99% SLO and the budget would be gone in about 2 days. "
         "Guarded: needs 10+ pay requests in 5m.",
         "critical", {"tempo_traces": TEMPO_ERRORS, "loki_logs": LOKI_PAY}, "ml-slo", "2m"),
    rule("ml-pay-burn-slow", "Payment SLO slow burn (ticket)",
         f'({burn("1h")} > 6) and {GUARD_PAY}',
         "Payment error budget burning at {{ $values.B }}x over 1h",
         "A sustained gateway or seat problem is eating the error budget.",
         "warning", {"tempo_traces": TEMPO_ERRORS, "loki_logs": LOKI_PAY}, "ml-slo", "10m"),
    rule("ml-gateway-latency", "Payment gateway latency high",
         '(histogram_quantile(0.95, sum by (le) (rate(gateway_call_seconds_bucket[5m]))) > 2) and (sum(increase(gateway_call_seconds_count[5m])) >= 5)',
         "Gateway p95 is {{ $values.B }}s",
         "Gateway p95 above 2s with at least 5 calls in 5m. Slow gateway runs into the 30s hold and the 5s gateway timeout.",
         "warning", {"tempo_traces": TEMPO_ERRORS, "loki_logs": LOKI_PAY}, "ml-payment", "3m"),
    rule("ml-ticket-issue-lag", "Ticket issue lag (pay-to-ticket p95)",
         '(histogram_quantile(0.95, sum by (le) (rate(pay_to_ticket_seconds_bucket[5m]))) > 5) and (sum(increase(pay_to_ticket_seconds_count[5m])) >= 5)',
         "Pay-to-ticket p95 is {{ $values.B }}s",
         "Commuters wait more than 5s between paying and getting a ticket.",
         "warning", {"tempo_traces": TEMPO_ERRORS, "loki_logs": LOKI_PAY}, "ml-slo", "3m"),
    rule("ml-dropoff-spike", "Booking drop-off spike",
         '((sum(increase(booking_transitions_total{status="CONFIRMED"}[10m])) / sum(increase(booking_transitions_total{status="HELD"}[10m]))) < 0.5) and (sum(increase(booking_transitions_total{status="HELD"}[10m])) >= 20)',
         "Completion rate has fallen below 50%",
         "Fewer than half of held bookings are confirmed. Guarded: needs 20+ holds in 10m.",
         "warning", {"tempo_traces": TEMPO_ERRORS, "loki_logs": LOKI_PAY}, "ml-journey", "5m"),
]

groups = {"apiVersion": 1, "groups": [
    {"orgId": 1, "name": "money-at-risk", "folder": "Mumbai Local SRE", "interval": "30s", "rules": rules_money},
    {"orgId": 1, "name": "slo-and-latency", "folder": "Mumbai Local SRE", "interval": "1m", "rules": rules_slo},
]}
(OUT / "rules.yml").write_text(json.dumps(groups, indent=1), encoding="utf-8")

contact = {"apiVersion": 1,
           "contactPoints": [{"orgId": 1, "name": "mumbai-local-oncall", "receivers": [
               {"uid": "ml-oncall-discord", "type": "discord",
                "settings": {"url": "$__env{DISCORD_WEBHOOK_URL}", "use_discord_username": False,
                             "title": '{{ template "default.title" . }}',
                             "message": '{{ template "default.message" . }}'},
                "disableResolveMessage": False}]}],
           "policies": [{"orgId": 1, "receiver": "mumbai-local-oncall",
                         "group_by": ["alertname"], "group_wait": "10s", "group_interval": "1m",
                         "repeat_interval": "2h"}]}
(OUT / "notifications.yml").write_text(json.dumps(contact, indent=1), encoding="utf-8")
print("wrote rules.yml and notifications.yml:", sum(len(g["rules"]) for g in groups["groups"]), "rules")
