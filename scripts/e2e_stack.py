"""Isolated stack for browser tests: in-memory datastore, API, worker and the production build of the frontend.

    python scripts/e2e_stack.py --port 4180        # used by `npm run e2e`; never touches .local data
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys

import local_stack as L

if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--port", type=int, default=4180)
    q = a.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    web = L.ROOT / "frontend"
    subprocess.run(["npx", "vite", "build", "--outDir", "node_modules/.e2e-dist", "--emptyOutDir", "--logLevel", "warn"], cwd=web, check=True, env=os.environ | {"VITE_AUTH_MODE": "dev"})
    with L.Stack(None, None, None, quiet=True, WINTERGRID_RATE_PER_MINUTE="6000") as s:
        origin = s.url.split("/api/")[0]
        p = subprocess.Popen(["npx", "vite", "preview", "--outDir", "node_modules/.e2e-dist", "--host", "127.0.0.1", "--port", str(q.port), "--strictPort"], cwd=web, env=os.environ | {"WINTERGRID_API": origin})
        print(f"web http://127.0.0.1:{q.port} -> {origin}", flush=True)
        try:
            p.wait()
        finally:
            p.terminate()
