"""Run the k6 rush-hour load inside Docker on the compose network (nothing to install).

    python scripts/run_k6.py --rps 5 --duration 90s [--gateway-mode limbo]
"""
import argparse
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser()
ap.add_argument("--rps", default="4")
ap.add_argument("--duration", default="60s")
ap.add_argument("--gateway-mode", default="", help="ok|down|slow|flaky|limbo|mystery (reset to ok afterwards)")
a = ap.parse_args()

net = subprocess.check_output(
    ["docker", "inspect", "ticket-mysql", "--format",
     "{{range $k,$v := .NetworkSettings.Networks}}{{$k}}{{end}}"], text=True).strip()
import os
import re
import time

m = re.fullmatch(r"(\d+)([sm])", a.duration)
budget = int(m.group(1)) * (60 if m.group(2) == "m" else 1) + 120   # load + longest flow + slack
name = f"k6-rush-{int(time.time())}"
cmd = ["docker", "run", "--rm", "-i", "--name", name, "--network", net,
       "-v", f"{ROOT / 'scripts' / 'k6'}:/s:ro",
       "-e", f"RPS={a.rps}", "-e", f"DURATION={a.duration}", "-e", f"GATEWAY_MODE={a.gateway_mode}",
       "grafana/k6", "run", "--quiet", "/s/rush_hour.js"]
try:
    code = subprocess.call(cmd, env={**os.environ, "MSYS_NO_PATHCONV": "1"}, timeout=budget)
except subprocess.TimeoutExpired:
    # Watchdog: never let a stuck load run hold the gateway in a fault mode.
    subprocess.call(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL)
    if a.gateway_mode:
        subprocess.call(["docker", "exec", "mock-gateway", "python", "-c",
                         "import urllib.request,json;urllib.request.urlopen(urllib.request.Request("
                         "'http://127.0.0.1:8005/admin/mode',data=b'{\"mode\":\"ok\"}',"
                         "headers={'Content-Type':'application/json'},method='POST'))"])
    print(f"k6 exceeded {budget}s and was stopped by the watchdog")
    code = 124
raise SystemExit(code)
