# Observability Hackathon 2026 - Track 3 Starter Kit

## Mumbai Local Tracker: end-to-end observability for ticketing and payments

> **Team NOVA submission guide (what was built, how to verify, demo script): [docs/NOVA_SUBMISSION.md](docs/NOVA_SUBMISSION.md)**

This repository is a working **Mumbai Local ticketing and payment system** (5 FastAPI microservices and MySQL) next to an
**empty Grafana LGTM stack** (Grafana, Loki, Tempo, Prometheus and an OpenTelemetry Collector).

**Read [`PROBLEM_STATEMENT.md`](PROBLEM_STATEMENT.md) first.** It describes the task, the mandatory deliverables and the judging criteria.
This README only explains how to run the stack.

The services are intentionally **not instrumented**: there is no OpenTelemetry tracing, no `/metrics` endpoint, no dashboards and no alert rules.
Keep the `/api/v1/*` contracts ([`docs/shared-contracts.md`](docs/shared-contracts.md)) and the business rules BR1-BR4
([`docs/business-rules.md`](docs/business-rules.md)) working while you build on top.

---

## Services and ports

| Service | Port | API docs / UI | Database |
|---|---|---|---|
| frontend (commuter UI) | 8080 | http://localhost:8080 | none |
| booking-service | 8001 | http://localhost:8001/docs | booking_db |
| seat-service | 8002 | http://localhost:8002/docs | seat_db |
| payment-service | 8003 | http://localhost:8003/docs | payment_db |
| notification-service | 8004 | http://localhost:8004/docs | notification_db |
| mock-gateway (payment provider) | 8005 | http://localhost:8005/docs | none |

| Observability | Port |
|---|---|
| Grafana (anonymous local access) | 3000 |
| Prometheus | 9090 |
| Tempo | 3200 |
| Loki | 3100 |
| OTel Collector (OTLP gRPC / HTTP) | 4317 / 4318 |

Flow of a booking: `booking-service -> seat-service (DB) -> payment-service -> mock-gateway`, then `-> notification-service`.

## Quick start

Requirements: Docker Desktop (running), designed for 8-16 GB laptops. Python 3.11+ is needed only for the helper scripts.

```
cp .env.example .env            # Windows cmd: copy .env.example .env
docker compose up --build -d
docker compose ps               # wait until the services are healthy (a few minutes the first time)
```

Open the **commuter storefront** at http://localhost:8080 to pick a corridor, hold slots, pay/retry, and inspect notification records and `X-Correlation-Id` headers. Open **Grafana** at http://localhost:3000 (it starts with Prometheus, Tempo and Loki datasources and nothing else).

Try one booking (Mac/Linux/Git Bash), or use the API docs pages above:
```
curl http://localhost:8002/api/v1/events/2/seats
curl -X POST http://localhost:8001/api/v1/bookings -H "Content-Type: application/json" \
  -d '{"eventId":2,"seats":["C010"],"customerEmail":"demo@example.com"}'
curl -X POST http://localhost:8001/api/v1/bookings/<bookingId>/pay -H "Idempotency-Key: demo-1"
```

## Mumbai Local seed data (INR)

| Event | Corridor | Seats |
|---|---|---|
| 1 | Western Line: Churchgate - Virar | `W001..W300` (plus `A1..A5`, `B1..B5`) |
| 2 | Central Line: CSMT - Kalyan | `C001..C300` |
| 3 | Harbour Line: CSMT - Panvel | `H001..H300` |

Default fare: `SEAT_PRICE=35.00` (INR), set in `.env`.

## Generate traffic

```
pip install httpx
python scripts/rush_hour_sim.py --mode steady --rps 2
python scripts/rush_hour_sim.py --mode rush   --rps 5
python scripts/rush_hour_sim.py --mode chaos  --rps 8 --duration 120
```

The simulator mixes valid bookings and payments, contended seat bookings (`409 SEAT_UNAVAILABLE`), duplicate "second tap" retries
(`409` / `422` / idempotent replays) and payments on expired holds (`409 HOLD_EXPIRED`), and prints a summary at the end.

## Reset the database

Wipes all bookings, payments and seat state and re-seeds:

```
docker compose down -v
docker compose up --build -d
```

## Tests

Each service has its own `app` package, so run tests from inside the service folder:

```
cd services/mock-gateway && pip install -r requirements.txt && pytest
```

Repeat for `seat-service`, `payment-service`, `booking-service` and `notification-service`.
The notification tests need a database: set `DB_URL=sqlite:///notif_test.db` first (`export` on Mac/Linux, `set` on Windows cmd).

With the stack running, check the baseline business rules end to end:
```
python scripts/e2e_booking_flow.py --event 2 --seats C001,C002,C003,C004,C005
```
It needs five free seats, so use other seats or reset if you see "already sold".

## Troubleshooting

| Problem | Fix |
|---|---|
| `failed to connect to the docker API` | Docker Desktop isn't running. Start it and wait until the engine is running |
| Requests time out or everything is slow | Give Docker Desktop more memory, close other heavy apps, or temporarily stop the monitoring containers: `docker compose stop grafana loki tempo prometheus otel-collector` |
| `409 ... already sold` | Those seats were used by earlier runs. Use other seats or reset the database |
| A service is unhealthy | `docker compose logs <service-name> --tail 50` |

## Repository layout

```
docker-compose.yml     the whole stack
.env.example           copy to .env
PROBLEM_STATEMENT.md   task and judging criteria
docs/                  API contracts and business rules BR1-BR4
services/              frontend, booking, seat, payment, notification, mock-gateway
observability/         Collector, Prometheus, Tempo and Grafana datasource config
scripts/               traffic sims, k6, chaos/blind drills, dashboard + alert generators, MCP smoke test
services/copilot       Rail Rakshak AI backend (OpenAI + mcp-grafana); UI in services/orderpulse-ui
```

## Ground Rules for Participants

- **Work locally or in your own private copy/fork.** Do **not** push dashboards, instrumentation solutions, or pull requests back to this starter repository.
- *(If local Docker hits a TLS proxy during build, run `DOCKER_BUILDKIT=0 docker compose build`.)*

All passwords in this repo are fake and local only. See [`ACKNOWLEDGMENTS.md`](ACKNOWLEDGMENTS.md).