"""Verify mcp-grafana can reach Prometheus, Loki, Tempo and alert rules. Run before judging.

    python scripts/mcp_smoke_test.py
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
p = subprocess.Popen(["docker", "run", "--rm", "-i", "--env-file", str(ROOT / ".env.mcp"),
                      "mcp/grafana", "-t", "stdio"],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)


def send(o):
    p.stdin.write(json.dumps(o) + "\n")
    p.stdin.flush()


def recv():
    while True:
        line = p.stdout.readline()
        if not line:
            return None
        try:
            return json.loads(line)
        except ValueError:
            continue


send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "1"}}})
recv()
send({"jsonrpc": "2.0", "method": "notifications/initialized"})

CHECKS = [
    ("prometheus", "query_prometheus", {"datasourceUid": "prometheus", "expr": "sum(http_requests_total)",
                                        "queryType": "instant", "startTime": "now", "endTime": "now"}),
    ("loki", "query_loki_logs", {"datasourceUid": "loki", "logql": '{service_name="booking-service"}', "limit": 1}),
    ("tempo", "grafana_api_request", {"method": "GET", "endpoint": "/api/datasources/proxy/uid/tempo/api/search?limit=1"}),
    ("alerts", "alerting_manage_rules", {"operation": "list", "limit": 1}),
]
failed = 0
for i, (name, tool, args) in enumerate(CHECKS, start=2):
    send({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": tool, "arguments": args}})
    r = (recv() or {}).get("result", {})
    ok = bool(r) and not r.get("isError")
    failed += not ok
    print(("PASS " if ok else "FAIL ") + name)
p.terminate()
sys.exit(1 if failed else 0)
