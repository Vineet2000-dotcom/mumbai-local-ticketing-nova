// Mumbai Local rush-hour load (k6). Mirrors scripts/rush_hour_sim.py's traffic mix.
//
//   python scripts/run_k6.py --rps 5 --duration 90s --gateway-mode ok
//
// Env: BASE, GATEWAY, RPS, DURATION, GATEWAY_MODE (ok|down|slow|flaky|limbo|mystery), HOLD_SECONDS
import http from 'k6/http';
import exec from 'k6/execution';
import { sleep } from 'k6';
import { Counter } from 'k6/metrics';

const BASE = __ENV.BASE || 'http://booking-service:8001';
const GATEWAY = __ENV.GATEWAY || 'http://mock-gateway:8005';
const HOLD = parseInt(__ENV.HOLD_SECONDS || '30');
const MODE = __ENV.GATEWAY_MODE || '';
const outcomes = new Counter('flow_outcome');

export const options = {
  scenarios: {
    rush: {
      executor: 'constant-arrival-rate',
      rate: parseInt(__ENV.RPS || '4'), timeUnit: '1s',
      duration: __ENV.DURATION || '60s',
      preAllocatedVUs: 40, maxVUs: 400,
      gracefulStop: '45s',          // longest flow sleeps HOLD+2 s, then pays
    },
  },
  discardResponseBodies: false,
  httpDebug: '',
};

const CORRIDORS = [[1, 'W'], [2, 'C'], [3, 'H']];
const J = { headers: { 'Content-Type': 'application/json' }, timeout: '20s' };
const pad = (n) => String(n).padStart(3, '0');

function create(event, seat, tag) {
  const r = http.post(`${BASE}/api/v1/bookings`,
    JSON.stringify({ eventId: event, seats: [seat], customerEmail: `k6-${tag}@example.com` }),
    { ...J, tags: { step: 'create' } });
  outcomes.add(1, { flow: tag, step: 'create', status: String(r.status) });
  return r;
}
function pay(id, key, tag) {
  const r = http.post(`${BASE}/api/v1/bookings/${id}/pay`, null,
    { headers: { 'Idempotency-Key': key }, timeout: '20s', tags: { step: 'pay' } });
  outcomes.add(1, { flow: tag, step: 'pay', status: String(r.status) });
  return r;
}

export function setup() {
  if (MODE) http.post(`${GATEWAY}/admin/mode`, JSON.stringify({ mode: MODE }), J);
  return { runId: Date.now().toString(36) };
}
export function teardown() {
  if (MODE) http.post(`${GATEWAY}/admin/mode`, JSON.stringify({ mode: 'ok' }), J);
}

export default function (data) {
  const n = exec.scenario.iterationInTest;
  const [event, prefix] = CORRIDORS[n % 3];
  const fresh = `${prefix}${pad(((Math.floor(n / 3)) % 300) + 1)}`;   // unique seat per iteration
  const key = `k6-${data.runId}-${n}`;
  const roll = Math.random();

  if (roll < 0.62) {                       // normal: hold, then pay
    const r = create(event, fresh, 'normal');
    if (r.status === 201) { sleep(Math.random() * 2); pay(r.json('bookingId'), key, 'normal'); }
  } else if (roll < 0.74) {                // contention: hot seats -> 409 SEAT_UNAVAILABLE
    create(event, `${prefix}${pad(1 + Math.floor(Math.random() * 12))}`, 'contention');
  } else if (roll < 0.86) {                // double tap: same key twice -> replay / 409
    const r = create(event, fresh, 'duplicate');
    if (r.status === 201) { const id = r.json('bookingId'); pay(id, key, 'duplicate'); pay(id, key, 'duplicate'); }
  } else if (roll < 0.91) {                // key reuse across bookings -> 422
    const a = create(event, fresh, 'keyreuse');
    const [e2, p2] = CORRIDORS[(n + 1) % 3];
    const b = create(e2, `${p2}${pad(((Math.floor(n / 3) + 150) % 300) + 1)}`, 'keyreuse');
    if (a.status === 201 && b.status === 201) { pay(a.json('bookingId'), key, 'keyreuse'); pay(b.json('bookingId'), key, 'keyreuse'); }
  } else if (roll < 0.96) {                // pay after the hold lapsed -> 409 HOLD_EXPIRED
    const r = create(event, fresh, 'expired');
    if (r.status === 201) { sleep(HOLD + 2); pay(r.json('bookingId'), key, 'expired'); }
  } else {                                 // pay at the edge of expiry -> REFUND_REQUIRED when gateway is slow
    const r = create(event, fresh, 'limbo');
    if (r.status === 201) { sleep(HOLD - 3); pay(r.json('bookingId'), key, 'limbo'); }
  }
}
