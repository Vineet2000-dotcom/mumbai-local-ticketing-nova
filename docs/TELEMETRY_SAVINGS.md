# Telemetry savings (collector hygiene)

Identical k6 load both times (4 rps x 60s, normal traffic mix). Before = starter pass-through collector. After = filtering + PII redaction + tail sampling (100% of errors, slow calls, HOLD_EXPIRED / REFUND_REQUIRED and expiry spans kept).

| Signal | Before | After | Saved |
|---|---|---|---|
| Spans sent to Tempo | 13,325 | 2,612 | 80% |
| Log records sent to Loki | 3,644 | 3,728 | -2% |
| Bytes ingested by Tempo | 3,400,656 | 772,862 | 77% |
| Bytes ingested by Loki | 1,337,591 | 1,375,096 | -3% |

Spans received by the collector: before 13,325, after 13,589 (the load is comparable; the difference is what the collector drops or samples out).

## Reading the numbers

- **Traces: about 80% fewer spans and 77% fewer bytes.** The collector keeps 100% of error traces, traces slower
  than 1 s, any trace carrying `refund.required`, 4xx/5xx traces, and every hold-expiry span; routine successes are
  sampled at 10%. The services also exclude `/health` and `/metrics` from tracing at the source.
- **Logs: no reduction, by design.** `/health` and `/metrics` request/response log lines are muted inside each
  service (`ProbeNoiseFilter` in `app/telemetry.py`), so they are absent from the "before" run as well. What
  remains are business events (bookings, payments, expiries, `REFUND_REQUIRED`), which we keep in full. Emails are
  masked before export either way.
- Single run per side with the same randomised k6 mix, so expect a few percent of run-to-run noise.
  Reproduce with `python scripts/savings_report.py`.
