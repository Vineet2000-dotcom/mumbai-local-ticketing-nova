"""Free every seat again (confirmed seats are never released, so repeated load runs exhaust them).

    python scripts/reset_inventory.py
Only touches seat_db.seats; bookings and payments are left as they are.
"""
import subprocess

SQL = ("UPDATE seats SET status='AVAILABLE', booking_id=NULL, hold_expires_at=NULL "
       "WHERE status <> 'AVAILABLE'; SELECT ROW_COUNT();")
out = subprocess.check_output(
    ["docker", "exec", "ticket-mysql", "mysql", "-uroot", "-prootpass", "-N", "seat_db", "-e", SQL],
    text=True, stderr=subprocess.DEVNULL)
print("seats freed:", out.strip())
