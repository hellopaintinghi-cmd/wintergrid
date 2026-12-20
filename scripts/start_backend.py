"""One command for local development: DynamoDB Local, seed data, worker and API. No AWS account needed.

    python scripts/start_backend.py                 # data kept in .local/dynamodb-data
    python scripts/start_backend.py --fresh         # empty in-memory datastore, seeded
"""
from __future__ import annotations

import argparse
import signal
import sys
import time

import local_stack as L

if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--port", type=int, default=8000)
    a.add_argument("--db-port", type=int, default=8123)
    a.add_argument("--fresh", action="store_true")
    a.add_argument("--cors", default="http://localhost:5173,http://localhost:3000", help="allowed frontend origins")
    q = a.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))       # also stop the child processes
    if L.up(q.port):
        raise SystemExit(f"port {q.port} is already in use; choose another with --port")
    with L.Stack(q.port, q.db_port, None if q.fresh else L.ROOT / ".local/dynamodb-data", quiet=False, WINTERGRID_CORS_ORIGINS=q.cors) as s:
        print(f"\nWinterGrid API (LOCAL, synthetic data, development sign-in)\n  docs   {s.url}/docs\n  token  curl -s -X POST {s.url}/dev/token -H 'content-type: application/json' -d '{{\"user\":\"dev-coordinator-1\"}}'\n"
              "  users  dev-coordinator-1, dev-operator-DC01, dev-shelter-SH01, dev-volunteer-V002\nStop with Ctrl+C.\n")
        try:
            while all(p.poll() is None for p in s.procs):
                time.sleep(1)
            print("A process stopped; shutting down.")
        except KeyboardInterrupt:
            pass
