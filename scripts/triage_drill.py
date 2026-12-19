"""Fault drills scored against the AI copilot: inject a gateway fault under k6 load, record what Prometheus/alerting
show, ask the copilot (which is NOT told the mode) and score its diagnosis. Writes docs/CHAOS_DRILL_RESULTS.md.

    python scripts/triage_drill.py mystery flaky down
"""
import json
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROM, GRAFANA, COPILOT = "http://localhost:9090", "http://localhost:3000", "http://localhost:8000"
ASK = "Which service is failing, and why? Are passengers being charged without getting a ticket?"
LOAD_S, WAIT_BEFORE_ASK, COOLDOWN = 110, 65, 50

# words that identify each mode in an honest diagnosis (any one counts) + the hop that must be named
SIGNATURE = {
    "down": (["down", "503", "unavailable", "unreachable", "5xx"], "gateway"),
    "slow": (["slow", "timeout", "timed out", "10 s", "10s"], "gateway"),
    "flaky": (["flaky", "intermittent", "mixed", "503", "5xx"], "gateway"),
    "limbo": (["limbo", "late approv", "hold expir", "refund_required"], "gateway"),
    "mystery": (["mystery", "intermittent", "5xx", "503", "latency", "delay"], "gateway"),
}


def get(url, timeout=30):
    return json.load(urllib.request.urlopen(url, timeout=timeout))


def q(expr):
    try:
        r = get(f"{PROM}/api/v1/query?query={urllib.parse.quote(expr)}")["data"]["result"]
        return round(float(r[0]["value"][1]), 3) if r else 0.0
    except Exception:
        return None


def alerts():
    try:
        return sorted({a["labels"].get("alertname") for a in get(f"{GRAFANA}/api/alertmanager/grafana/api/v2/alerts")
                       if a["status"]["state"] == "active"})
    except Exception:
        return []


def ask_copilot():
    req = urllib.request.Request(f"{COPILOT}/api/chat", data=json.dumps({"message": ASK, "minutes": 5}).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        d = json.load(urllib.request.urlopen(req, timeout=300))
        return d["answer"], len(d["evidence"]), round(time.time() - t0)
    except Exception as exc:
        return {"root_cause": f"copilot failed: {exc}", "evidence": []}, 0, round(time.time() - t0)


def drill(mode):
    subprocess.run([sys.executable, str(ROOT / "scripts" / "reset_inventory.py")], capture_output=True)
    k6 = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "run_k6.py"), "--rps", "8", "--duration",
                           f"{LOAD_S}s", "--gateway-mode", mode], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0 = time.time()
    time.sleep(WAIT_BEFORE_ASK)
    snap = {
        "gateway_p95_s": q('histogram_quantile(0.95, sum by (le) (rate(gateway_call_seconds_bucket[1m])))'),
        "calls_per_min": {r: q(f'sum(rate(gateway_calls_total{{result="{r}"}}[1m]))*60')
                          for r in ("ok", "timeout", "http_5xx", "error")},
        "refund_required_inr_1m": q("sum(increase(refund_required_inr_total[1m]))"),
        "unknown_state_inr_1m": q('sum(increase(payment_amount_inr_total{outcome="gateway_unavailable"}[1m]))'),
        "hold_expiries_1m": q("sum(increase(seat_holds_expired_total[1m]))"),
        "alerts_active": alerts(),
    }
    answer, n_queries, ask_s = ask_copilot()
    k6.wait()
    text = json.dumps(answer).lower()
    words, hop = SIGNATURE[mode]
    return {"mode": mode, "seconds_to_snapshot": round(time.time() - t0 - ask_s - (LOAD_S - WAIT_BEFORE_ASK)),
            "snapshot": snap, "answer": answer, "copilot_queries": n_queries, "copilot_seconds": ask_s,
            "names_gateway": hop in text, "mode_signal_found": any(w in text for w in words),
            "names_current_mode_explicitly": mode in text}


def main(modes):
    results = []
    for i, m in enumerate(modes):
        print(f"[{datetime.now():%H:%M:%S}] drill {m}", flush=True)
        results.append(drill(m))
        print(json.dumps({k: results[-1][k] for k in ("mode", "names_gateway", "mode_signal_found")}), flush=True)
        if i < len(modes) - 1:
            time.sleep(COOLDOWN)
    store = ROOT / "docs" / ".drill_results.json"      # merge with earlier drills so modes can be re-run singly
    merged = json.loads(store.read_text(encoding="utf-8")) if store.exists() else {}
    merged.update({r["mode"]: r for r in results})
    store.write_text(json.dumps(merged), encoding="utf-8")
    results = [merged[m] for m in ("mystery", "flaky", "down", "slow", "limbo") if m in merged]
    lines = ["# Chaos drill results (AI copilot triage)", "",
             f"Run {datetime.now():%Y-%m-%d %H:%M}. Each drill: `run_k6.py --rps 8 --duration {LOAD_S}s --gateway-mode <mode>`; "
             f"snapshot and copilot question at ~{WAIT_BEFORE_ASK}s. The copilot is never told the mode.", "",
             "| Mode | Gateway named | Mode signal in answer | Mode named outright | Alerts active at snapshot | Copilot (queries / s) |",
             "|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['mode']} | {'yes' if r['names_gateway'] else 'NO'} | {'yes' if r['mode_signal_found'] else 'NO'} | "
                     f"{'yes' if r['names_current_mode_explicitly'] else 'no'} | {', '.join(r['snapshot']['alerts_active']) or 'none'} | "
                     f"{r['copilot_queries']} / {r['copilot_seconds']} |")
    for r in results:
        s, a = r["snapshot"], r["answer"]
        lines += ["", f"## {r['mode']}", "", f"- Gateway p95 (1m): {s['gateway_p95_s']} s; calls/min by result: {s['calls_per_min']}",
                  f"- INR refund-due (1m): {s['refund_required_inr_1m']}; INR unknown state (1m): {s['unknown_state_inr_1m']}; hold expiries (1m): {s['hold_expiries_1m']}",
                  f"- Alerts active: {', '.join(s['alerts_active']) or 'none'}",
                  f"- Copilot root cause: {a.get('root_cause')}", f"- Confidence: {a.get('confidence')}",
                  "- Evidence: " + " | ".join(a.get("evidence", [])[:4]),
                  f"- Example bookings: {', '.join((a.get('affected_bookings') or [])[:3]) or 'none'}",
                  f"- Rupees: {a.get('rupees_at_risk')}"]
    lines += ["", "Scoring is keyword-based on the copilot's text (a sanity check, not a proof); read each root cause above.",
              "`limbo` and `slow` were rehearsed earlier (see docs/TELEMETRY_SAVINGS.md and docs/INCIDENT_TRIAGE.md)."]
    (ROOT / "docs" / "CHAOS_DRILL_RESULTS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("wrote docs/CHAOS_DRILL_RESULTS.md")


if __name__ == "__main__":
    main(sys.argv[1:] or ["mystery", "flaky", "down"])
