"""Create a read-only Grafana service account + token and write .env.mcp for mcp-grafana.

Run once per machine after `docker compose up` (Grafana allows anonymous admin locally):
    python scripts/setup_mcp_token.py
"""
import json
import urllib.request
from pathlib import Path

GRAFANA = "http://localhost:3000"
ROOT = Path(__file__).resolve().parent.parent


def call(method, path, body=None):
    req = urllib.request.Request(GRAFANA + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req))


found = call("GET", "/api/serviceaccounts/search?query=mcp-grafana-readonly")["serviceAccounts"]
sa = found[0] if found else call("POST", "/api/serviceaccounts",
                                 {"name": "mcp-grafana-readonly", "role": "Viewer"})
token = call("POST", f"/api/serviceaccounts/{sa['id']}/tokens",
             {"name": f"mcp-{__import__('time').strftime('%Y%m%d%H%M%S')}"})["key"]
(ROOT / ".env.mcp").write_text(
    f"GRAFANA_URL=http://host.docker.internal:3000\nGRAFANA_SERVICE_ACCOUNT_TOKEN={token}\n")
print("wrote .env.mcp (gitignored). Restart your MCP client to pick it up.")
