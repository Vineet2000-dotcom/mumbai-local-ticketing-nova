"""Before/after telemetry savings for the collector hygiene (filtering + tail sampling).

    python scripts/savings_report.py [--rps 4] [--seconds 60]

Runs the SAME k6 load twice: once through the starter pass-through collector (baseline), once
through the real config. Reads what the collector received vs what Tempo/Loki ingested.
Always restores the real collector config. Writes docs/TELEMETRY_SAVINGS.md.
"""
import argparse
import json
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIVE = ROOT / "observability" / "otel-collector-config.yml"
BASE = ROOT / "observability" / "otel-collector-config.baseline.yml"
BACKUP = ROOT / "observability" / ".otel-collector-config.real.bak"


def text(url):
    return urllib.request.urlopen(url, timeout=10).read().decode()


def metric_sum(url, name, label_filter=""):
    total = 0.0
    for line in text(url).splitlines():
        if line.startswith(name) and label_filter in line:
            try:
                total += float(line.rsplit(" ", 1)[1])
            except ValueError:
                pass
    return total


def snapshot():
    prom = lambda q: _prom(q)
    return {
        "spans_in": prom("sum(otelcol_receiver_accepted_spans)"),
        "spans_out": prom("sum(otelcol_exporter_sent_spans)"),
        "logs_in": prom("sum(otelcol_receiver_accepted_log_records)"),
        "logs_out": prom("sum(otelcol_exporter_sent_log_records)"),
        "tempo_bytes": metric_sum("http://localhost:3200/metrics", "tempo_distributor_bytes_received_total"),
        "loki_bytes": metric_sum("http://localhost:3100/metrics", "loki_distributor_bytes_received_total"),
    }


def _prom(q):
    import urllib.parse
    r = json.load(urllib.request.urlopen("http://localhost:9090/api/v1/query?" + urllib.parse.urlencode({"query": q}), timeout=10))
    res = r["data"]["result"]
    return float(res[0]["value"][1]) if res else 0.0


def restart_collector():
    subprocess.check_call(["docker", "compose", "restart", "otel-collector"], cwd=ROOT,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(15)


def run_load(rps, seconds):
    subprocess.call([sys.executable, str(ROOT / "scripts" / "reset_inventory.py")], stdout=subprocess.DEVNULL)
    before = snapshot()
    subprocess.call([sys.executable, str(ROOT / "scripts" / "run_k6.py"), "--rps", str(rps),
                     "--duration", f"{seconds}s"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(40)   # tail-sampling decision wait + export flush + Prometheus scrape
    after = snapshot()
    return {k: after[k] - before[k] for k in before}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rps", type=int, default=4)
    ap.add_argument("--seconds", type=int, default=60)
    a = ap.parse_args()
    shutil.copyfile(LIVE, BACKUP)
    try:
        shutil.copyfile(BASE, LIVE)
        restart_collector()
        print("baseline run ...", flush=True)
        before = run_load(a.rps, a.seconds)
    finally:
        shutil.copyfile(BACKUP, LIVE)
        BACKUP.unlink(missing_ok=True)
        restart_collector()
    print("optimised run ...", flush=True)
    after = run_load(a.rps, a.seconds)

    def pct(b, o):
        return f"{(1 - o / b) * 100:.0f}%" if b else "n/a"
    rows = [
        ("Spans sent to Tempo", before["spans_out"], after["spans_out"]),
        ("Log records sent to Loki", before["logs_out"], after["logs_out"]),
        ("Bytes ingested by Tempo", before["tempo_bytes"], after["tempo_bytes"]),
        ("Bytes ingested by Loki", before["loki_bytes"], after["loki_bytes"]),
    ]
    md = ["# Telemetry savings (collector hygiene)", "",
          f"Identical k6 load both times ({a.rps} rps x {a.seconds}s, normal traffic mix). "
          "Before = starter pass-through collector. After = filtering + PII redaction + tail sampling "
          "(100% of errors, slow calls, HOLD_EXPIRED / REFUND_REQUIRED and expiry spans kept).", "",
          "| Signal | Before | After | Saved |", "|---|---|---|---|"]
    for n, b, o in rows:
        md.append(f"| {n} | {b:,.0f} | {o:,.0f} | {pct(b, o)} |")
    md += ["", f"Spans received by the collector: before {before['spans_in']:,.0f}, after {after['spans_in']:,.0f} "
           "(the load is comparable; the difference is what the collector drops or samples out)."]
    md += ["", "## Reading the numbers", "",
           "- **Traces:** the collector keeps 100% of errors, slow (>1 s), refund.required, 4xx/5xx and hold-expiry "
           "traces; routine successes are sampled at 10%. /health and /metrics are also excluded at the source.",
           "- **Logs:** no reduction by design. /health and /metrics log lines are muted inside each service "
           "(ProbeNoiseFilter), so they are absent from the baseline too; the rest are business events kept in full.",
           "- Single run per side with a randomised k6 mix: expect a few percent of noise."]
    (ROOT / "docs" / "TELEMETRY_SAVINGS.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
