"""Blind-triage rehearsal: inject a RANDOM gateway fault under load; the answer is sealed in a file.

    python scripts/blind_inject.py <sealed_answer_file> [--seconds 70]

The triager (a person or an AI using mcp-grafana) must work out the fault, the failing hop, an affected
bookingId and the rupee impact WITHOUT opening the sealed file. Compare afterwards.
"""
import json
import random
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sealed = Path(sys.argv[1])
seconds = int(sys.argv[sys.argv.index("--seconds") + 1]) if "--seconds" in sys.argv else 70
mode = random.choice(["down", "slow", "flaky", "limbo", "mystery"])
sealed.write_text(json.dumps({"mode": mode, "started": time.strftime("%H:%M:%S")}), encoding="utf-8")
subprocess.call([sys.executable, str(ROOT / "scripts" / "reset_inventory.py")], stdout=subprocess.DEVNULL)
subprocess.call([sys.executable, str(ROOT / "scripts" / "run_k6.py"), "--rps", "4", "--duration", f"{seconds}s",
                 "--gateway-mode", mode], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
req = urllib.request.Request("http://localhost:8005/admin/mode", method="POST", data=b'{"mode":"ok"}',
                             headers={"Content-Type": "application/json"})
urllib.request.urlopen(req, timeout=5).read()
