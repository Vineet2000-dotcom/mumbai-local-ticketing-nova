# Chaos drill results (AI copilot triage)

Run 2026-12-19 15:19. Each drill: `run_k6.py --rps 8 --duration 110s --gateway-mode <mode>`; snapshot and copilot question at ~65s. The copilot is never told the mode.

| Mode | Gateway named | Mode signal in answer | Mode named outright | Alerts active at snapshot | Copilot (queries / s) |
|---|---|---|---|---|---|
| mystery | yes | yes | yes | High hold-expiry spike, Paid without ticket (REFUND_REQUIRED), Payment SLO fast burn (page), Payment SLO slow burn (ticket) | 31 / 173 |
| flaky | yes | yes | yes | High hold-expiry spike, Paid without ticket (REFUND_REQUIRED), Payment SLO fast burn (page), Payment SLO slow burn (ticket), Payment gateway latency high, Ticket issue lag (pay-to-ticket p95) | 29 / 130 |
| down | yes | yes | yes | High hold-expiry spike, Payment SLO fast burn (page), Payment SLO slow burn (ticket), Payment gateway latency high, Ticket issue lag (pay-to-ticket p95) | 16 / 92 |

## mystery

- Gateway p95 (1m): 4.801 s; calls/min by result: {'ok': 313.333, 'timeout': 0.0, 'http_5xx': 46.667, 'error': 0.0}
- INR refund-due (1m): 326.667; INR unknown state (1m): 1633.333; hold expiries (1m): 44.0
- Alerts active: High hold-expiry spike, Paid without ticket (REFUND_REQUIRED), Payment SLO fast burn (page), Payment SLO slow burn (ticket)
- Copilot root cause: The active fault is in the mock payment gateway, currently reporting mode `mystery`; payment-service is seeing both successful responses and HTTP 5xx errors, with elevated latency. Some payments succeed too late for booking/seat confirmation, so the hold expires and the booking is marked REFUND_REQUIRED rather than issuing a ticket.
- Confidence: high
- Evidence: The mock gateway’s `mystery` mode is active in the last 2 minutes: approved responses at 0.02857/s and failed responses at 0.01905/s; gateway calls show matching `ok` and `http_5xx` rates. | Gateway p95 latency was 4.82 seconds, and the high hold-expiry alert was firing. | In the last 5 minutes, refund-required metrics increased by 14.74 bookings across corridors; refund-required amounts totaled ₹515.79. | Booking-service logs explicitly report `REFUND_REQUIRED: paid but seats could not be confirmed (HOLD_EXPIRED)`; for example, booking `b75c686f-6c80-44a6-8b29-757853b11320`.
- Example bookings: b75c686f-6c80-44a6-8b29-757853b11320, 35fb01ab-9aad-462c-a45d-30c3036b65a4, 358013a5-8bd1-44fb-86e3-04458d43672b
- Rupees: {'limbo_inr': 515.79, 'unknown_state_inr': 3536.84}

## flaky

- Gateway p95 (1m): 5.96 s; calls/min by result: {'ok': 245.333, 'timeout': 25.333, 'http_5xx': 92.0, 'error': 0.0}
- INR refund-due (1m): 46.669; INR unknown state (1m): 4106.667; hold expiries (1m): 57.333
- Alerts active: High hold-expiry spike, Paid without ticket (REFUND_REQUIRED), Payment SLO fast burn (page), Payment SLO slow burn (ticket), Payment gateway latency high, Ticket issue lag (pay-to-ticket p95)
- Copilot root cause: The mock gateway is currently in flaky mode, returning both approvals and failures; the payment-service-to-gateway hop is failing intermittently (HTTP 5xx and timeouts). Delayed payment processing can outlast the 30-second seat hold, leaving booking-service unable to confirm seats after payment and recording REFUND_REQUIRED.
- Confidence: high
- Evidence: In the latest 2m, the gateway recorded 83.43 flaky failures and 227.43 flaky approvals; mystery and other modes recorded 0. | Over the latest 2m, gateway calls included 83.43 HTTP 5xx and 18.29 timeouts; gateway p95 latency was 5.88s in the 2m query. | Latest 2m refund-required increase was about 2.29 bookings / INR 80; the 5m increase was about 3.16 bookings / INR 110.53. | Over 5m, payment_amount_inr_total reported INR 6,484.21 as gateway_unavailable—money in an unknown state, not confirmation that it was charged.
- Example bookings: 3725251e-0c3e-46ad-a2bb-335e0a225168, b75c686f-6c80-44a6-8b29-757853b11320, 35fb01ab-9aad-462c-a45d-30c3036b65a4
- Rupees: {'limbo_inr': 110.53, 'unknown_state_inr': 6484.21}

## down

- Gateway p95 (1m): 0.048 s; calls/min by result: {'ok': 0.0, 'timeout': 0.0, 'http_5xx': 237.333, 'error': 0.0}
- INR refund-due (1m): 0.0; INR unknown state (1m): 8306.667; hold expiries (1m): 260.0
- Alerts active: High hold-expiry spike, Payment SLO fast burn (page), Payment SLO slow burn (ticket), Payment gateway latency high, Ticket issue lag (pay-to-ticket p95)
- Copilot root cause: The current failure is at the payment-service → mock payment gateway hop: in the last 2 minutes, gateway calls were returning HTTP 5xx in the gateway's down mode, and payment outcomes were marked gateway_unavailable. Earlier in the 5-minute window, passengers were charged without tickets when holds expired after payment; those refund-required events have stopped in the last 2 minutes.
- Confidence: high
- Evidence: Last 2 minutes: 236.57 gateway calls were http_5xx; the mock gateway recorded 236.57 down/failed responses and payment recorded 236.57 gateway_unavailable outcomes. | Across 5 minutes, refund-required metrics total approximately 3.25 events and INR 113.61 (Harbour: INR 75.74; Central: INR 37.87); the last-2-minute refund metrics are zero. | Booking-service logs confirm three earlier HOLD_EXPIRED / REFUND_REQUIRED bookings: 7b9a8c1a-5c46-4f03-a0a0-9ce370404d53, 9280c264-0dba-4e66-b598-299733309d8e, and bc202331-f40b-4687-b5f2-adccc68af5f3. | The 5-minute payment_amount_inr_total for gateway_unavailable is INR 14,736.84, classified by the metric catalog as money in an unknown state.
- Example bookings: 7b9a8c1a-5c46-4f03-a0a0-9ce370404d53, 9280c264-0dba-4e66-b598-299733309d8e, bc202331-f40b-4687-b5f2-adccc68af5f3
- Rupees: {'limbo_inr': 113.61, 'unknown_state_inr': 14736.84}

Scoring is keyword-based on the copilot's text (a sanity check, not a proof); read each root cause above.
`limbo` and `slow` were rehearsed earlier (see docs/TELEMETRY_SAVINGS.md and docs/INCIDENT_TRIAGE.md).
