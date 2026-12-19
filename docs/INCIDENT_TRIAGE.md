# Incident triage runbook (Grafana + `mcp-grafana`)

Goal: from a live fault, prove **root cause, failing service hop, affected `bookingId`, and rupee impact**
using only live metrics, logs and traces.

## Setup (once per machine)

```
docker compose up --build -d
python scripts/setup_mcp_token.py      # creates a read-only Grafana service account, writes .env.mcp
python scripts/mcp_smoke_test.py       # expect PASS x4: prometheus, loki, tempo, alerts
```

`.mcp.json` registers the `grafana` MCP server (docker image `mcp/grafana`, stdio). Restart the MCP client
(Claude Code: `/mcp`) after creating `.env.mcp`. `.env.mcp` holds a token and is gitignored.

Tool names: `query_prometheus` (needs `startTime` and `endTime`, e.g. `"now"`), `query_loki_logs`,
`alerting_manage_rules`, `search_dashboards`, `get_dashboard_panel_queries`, and `grafana_api_request`
for Tempo (this Tempo has no MCP endpoint, so go through Grafana's datasource proxy, see step 4).

## The 5-step path

1. **What is firing?** `alerting_manage_rules {operation: "list"}` or open dashboard `/d/ml-risk`.
2. **How big?** (metrics, rupees)
   - `sum by (corridor) (refund_required_inr_total)` = INR taken without a ticket.
   - `sum(increase(refund_required_total[1h]))` = number of bookings.
   - `histogram_quantile(0.95, sum by (le) (rate(gateway_call_seconds_bucket[5m])))` = gateway p95.
   - `sum by (result) (rate(gateway_calls_total[5m]))` = ok / timeout / http_5xx.
3. **Which bookings?** (logs) `query_loki_logs`, datasource `loki`:
   `{service_name="booking-service"} |= "REFUND_REQUIRED"`. Each line carries `bookingId`, `paymentId` and
   `trace_id` as structured metadata. Emails are masked.
4. **Which hop failed?** (trace) Open the `trace_id` from step 3, or search by attribute:
   - `GET /api/datasources/proxy/uid/tempo/api/traces/<trace_id>` via `grafana_api_request`
   - `GET /api/datasources/proxy/uid/tempo/api/search?q=<TraceQL>&limit=20`, with TraceQL such as
     `{ span.refund.required = "true" }`, `{ span.booking.id = "<id>" }`,
     `{ resource.service.name = "payment-service" && status = error }`, `{ name = "seat.hold_expired" }`.
   - Per-service error counts are in `serviceStats` of the search result. The span with
     `hold.expired_before_confirm = true` is the seat-service confirm that refused.
5. **Why?** Match the signature below, then confirm with the gateway span attribute `gateway.mode`.

## Fault signatures (from `services/mock-gateway/app/main.py`)

| Gateway mode | Behaviour | What you see |
|---|---|---|
| `down` | instant 503 `GATEWAY_DOWN` | `gateway_calls_total{result="http_5xx"}` jumps, payment `PAYMENT_GATEWAY_UNAVAILABLE`, no refunds (booking stays HELD) |
| `slow` | 10 s delay, gateway timeout is 5 s | `gateway_calls_total{result="timeout"}`, p95 pinned near 5 s, hold-expiry spike follows |
| `flaky` | ~27% 503, ~30% of calls delayed 2-6 s | mixed `ok` / `http_5xx`, wide p99, retries and idempotent replays rise |
| `limbo` | 3.5 s delay, then approves | **Paid-without-ticket**: gateway approves after the 30 s hold lapsed, so seat `confirm` returns `HOLD_EXPIRED`, booking logs `REFUND_REQUIRED`, INR counter rises |
| `mystery` | 1.5-4.5 s delay + ~15% 503 `MYSTERY_GATEWAY_FAILURE` | latency up and intermittent 503; slow payments push holds past expiry, so refunds can appear too |

Notification drops (`notification-service` `/admin/degrade`) never fail a booking: look at
`notifications_total{result="dropped"}`.

## Where the numbers live

| Question | Metric / attribute |
|---|---|
| INR in limbo | `refund_required_inr_total{corridor}` |
| Booking funnel | `booking_transitions_total{corridor,status}` |
| Gateway latency / failures | `gateway_call_seconds_*`, `gateway_calls_total{result}` |
| Idempotent replay vs 409/422 | `idempotency_events_total{kind}`, `payment_outcomes_total` |
| Hold expiry | `seat_holds_expired_total{corridor}` |
| Pay-to-ticket time | `pay_to_ticket_seconds_*` |
| Booking / payment ids | span attrs `booking.id`, `payment.id`, `refund.amount_inr`, `corridor`; log fields `bookingId`, `paymentId` (never Prometheus labels) |

Exemplars: on any latency or error panel, click a dot to open the exact Tempo trace.

## One-line prompt for the assistant

> Use the grafana MCP. Something is wrong with payments. Check firing alerts, quantify rupees at risk per corridor,
> list the affected bookingIds from Loki, open one trace in Tempo and tell me the failing hop and the root cause.

## Quoting the rupee impact correctly

- `refund_required_inr_total` = money we KNOW was charged with no ticket (paid, then `HOLD_EXPIRED`). Quote it as "refund due".
- `payment_amount_inr_total{outcome="gateway_unavailable"}` = money in an UNKNOWN state: payment-service gave up
  (timeout or 5xx) but the gateway may still have approved. This dominates in `slow` mode (gateway approves after the
  caller hung up). Quote it as "at risk, needs reconciliation", never as "lost" or "charged".
- Always give both numbers and the window, e.g. "₹778 refund due, ₹4,056 unknown state, last 10 min".
- The copilot (`services/copilot`, UI in `services/orderpulse-ui`) answers the same questions via mcp-grafana and
  reports both figures; its own cost/latency is on dashboard `/d/ml-llm`.
