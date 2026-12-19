"""Chaos drill: inject each payment-gateway fault under load and measure time-to-detect.

    python scripts/chaos_drill.py [--modes limbo,down,slow,flaky,mystery] [--rps 4] [--seconds 75]

For every mode it records, relative to the moment the fault is injected (t0):
  * first Prometheus signal  - the metric that proves the fault exists
  * Grafana alert pending / firing - only for rules that were NOT already active at t0
Results are printed and written to docs/CHAOS_DRILL_RESULTS.md.
"""
import argparse
import json
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROM = "http://localhost:9090"
GRAFANA = "http://localhost:3000"

# name -> (PromQL scalar, comparison, threshold). Signal = value minus value at t0 reaches threshold.
SIGNALS = {
    "gateway errors (5xx/timeout)": ('sum(gateway_calls_total{result!="ok"})', 1, "delta"),
    "gateway p95 > 2s": ('histogram_quantile(0.95, sum by (le) (rate(gateway_call_seconds_bucket[1m])))', 2, "abs"),
    "refund required": ("sum(refund_required_total)", 1, "delta"),
    "INR in limbo": ("sum(refund_required_inr_total)", 1, "delta"),
    "hold expiries (>=10)": ("sum(seat_holds_expired_total)", 10, "delta"),
}


def get(url):
    return json.load(urllib.request.urlopen(url, timeout=10))


def prom(q):
    try:
        r = get(f"{PROM}/api/v1/query?" + urllib.parse.urlencode({"query": q}))["data"]["result"]
        return float(r[0]["value"][1]) if r else 0.0
    except Exception:
        return 0.0


def rule_states():
    out = {}
    for g in get(f"{GRAFANA}/api/prometheus/grafana/api/v1/rules")["data"]["groups"]:
        for r in g["rules"]:
            out[r["name"]] = r["state"]
    return out


def set_mode(mode):
    req = urllib.request.Request("http://localhost:8005/admin/mode", method="POST",
                                 data=json.dumps({"mode": mode}).encode(),
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=5).read()


def drill(mode, rps, seconds):
    subprocess.call([sys.executable, str(ROOT / "scripts" / "reset_inventory.py")], stdout=subprocess.DEVNULL)
    set_mode("ok")
    time.sleep(3)
    base = {n: prom(q) for n, (q, _, kind) in SIGNALS.items()}
    start_states = rule_states()
    seen = {}      # signal name -> seconds
    alert_t = {}   # (rule, state) -> seconds
    stop = threading.Event()
    t0 = time.time()

    def poll():
        while not stop.is_set():
            now = time.time() - t0
            for n, (q, thr, kind) in SIGNALS.items():
                if n in seen:
                    continue
                v = prom(q)
                if (v - base[n] if kind == "delta" else v) >= thr:
                    seen[n] = round(now)
            try:
                for rname, st in rule_states().items():
                    if start_states.get(rname) != "inactive":
                        continue
                    if st in ("pending", "firing") and (rname, "pending") not in alert_t:
                        alert_t[(rname, "pending")] = round(now)
                    if st == "firing" and (rname, "firing") not in alert_t:
                        alert_t[(rname, "firing")] = round(now)
            except Exception:
                pass
            time.sleep(3)

    th = threading.Thread(target=poll, daemon=True)
    th.start()
    k6 = subprocess.call([sys.executable, str(ROOT / "scripts" / "run_k6.py"), "--rps", str(rps),
                          "--duration", f"{seconds}s", "--gateway-mode", mode],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(45)   # let evaluations catch up after the load ends
    stop.set()
    th.join(timeout=5)
    set_mode("ok")
    return {"mode": mode, "signals": seen, "alerts": alert_t, "already_active": sorted(
        n for n, s in start_states.items() if s != "inactive"), "k6_exit": k6}


def fmt(v):
    return f"{v}s" if v is not None else "-"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modes", default="limbo,down,slow,flaky,mystery")
    ap.add_argument("--rps", type=int, default=4)
    ap.add_argument("--seconds", type=int, default=75)
    a = ap.parse_args()

    results = []
    for m in a.modes.split(","):
        print(f"== drilling {m} ...", flush=True)
        r = drill(m, a.rps, a.seconds)
        results.append(r)
        print("   signals:", r["signals"], "\n   alerts:", {f"{k[0]}:{k[1]}": v for k, v in r["alerts"].items()}, flush=True)
        time.sleep(20)

    lines = ["# Chaos drill results", "",
             f"Load: k6 {a.rps} rps for {a.seconds}s per fault, gateway fault injected at t0 (seconds below are from t0).",
             "A dash means it never triggered in the window. Alerts already active at t0 are listed but cannot be timed.", ""]
    for r in results:
        lines += [f"## `{r['mode']}`", "", "| Signal in Prometheus | first seen |", "|---|---|"]
        for n in SIGNALS:
            lines.append(f"| {n} | {fmt(r['signals'].get(n))} |")
        lines += ["", "| Grafana alert | pending | firing |", "|---|---|---|"]
        names = sorted({k[0] for k in r["alerts"]})
        for n in names:
            lines.append(f"| {n} | {fmt(r['alerts'].get((n, 'pending')))} | {fmt(r['alerts'].get((n, 'firing')))} |")
        if not names:
            lines.append("| (none newly triggered) | - | - |")
        if r["already_active"]:
            lines.append(f"\nAlready active at t0 (not timeable): {', '.join(r['already_active'])}")
        lines.append("")
    out = ROOT / "docs" / "CHAOS_DRILL_RESULTS.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    main()
