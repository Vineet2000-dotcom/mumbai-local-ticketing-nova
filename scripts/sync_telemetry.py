"""Copy observability/python/telemetry.py into every service's app/ folder.

Each Docker build context is its own service folder, so the shared module is copied, not
imported. Edit the file under observability/python/ and re-run this script.
"""
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "observability" / "python" / "telemetry.py"
SERVICES = ["booking-service", "seat-service", "payment-service",
            "notification-service", "mock-gateway"]

for name in SERVICES:
    dest = ROOT / "services" / name / "app" / "telemetry.py"
    shutil.copyfile(SRC, dest)
    print("synced", dest.relative_to(ROOT))
