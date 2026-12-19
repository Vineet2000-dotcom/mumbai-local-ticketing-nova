"""Call one mcp-grafana tool from the command line (same server an AI assistant uses).

    python scripts/mcp_call.py query_prometheus '{"datasourceUid":"prometheus","expr":"up","queryType":"instant","startTime":"now","endTime":"now"}'
    python scripts/mcp_call.py grafana_api_request '{"method":"GET","endpoint":"/api/datasources/proxy/uid/tempo/api/traces/<id>"}'
Prints the tool's text result (truncated with --max N, default 6000).
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tool, args = sys.argv[1], json.loads(sys.argv[2] if len(sys.argv) > 2 else "{}")
limit = int(sys.argv[sys.argv.index("--max") + 1]) if "--max" in sys.argv else 6000
p = subprocess.Popen(["docker", "run", "--rm", "-i", "--env-file", str(ROOT / ".env.mcp"), "mcp/grafana", "-t", "stdio"],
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
    "protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "cli", "version": "1"}}})
recv()
send({"jsonrpc": "2.0", "method": "notifications/initialized"})
send({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": tool, "arguments": args}})
r = (recv() or {}).get("result", {})
p.terminate()
text = "\n".join(c.get("text", "") for c in r.get("content", []))
print(("ERROR: " if r.get("isError") else "") + text[:limit])
