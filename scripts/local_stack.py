"""Starts DynamoDB Local without Docker or a system Java. Used by start_backend.py, the demos and the tests.

Needs `pip install -r backend/requirements-dev.txt` (the jdk4py wheel brings a Java runtime). The emulator is downloaded once from
AWS's official URL, checked against the pinned SHA-256 and kept in .local/ (git-ignored).
"""
from __future__ import annotations

import hashlib
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
HOME = ROOT / ".local/dynamodb"
URL = "https://d1ni2b6xgvw0s0.cloudfront.net/v2.x/dynamodb_local_latest.tar.gz"
SHA256 = "7a94eb65f81aee270738751a4e5e3e6a7ad02a5d25194f55b83e08ec2ba6342b"                                   # version 3.3.2


def install() -> None:
    if (HOME / "DynamoDBLocal.jar").exists():
        return
    print("Downloading DynamoDB Local from AWS (42 MB, once)…")
    HOME.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".tar.gz") as f:
        with urllib.request.urlopen(URL, timeout=60) as r:
            while b := r.read(1 << 20):
                f.write(b)
        f.flush()
        got = hashlib.sha256(Path(f.name).read_bytes()).hexdigest()
        if got != SHA256:
            raise SystemExit(f"checksum {got} differs from the pinned one. AWS may have released a new version: verify it and update SHA256 in {__file__}.")
        with tarfile.open(f.name) as t:
            t.extractall(HOME, filter="data")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def up(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def start(port: int, data_dir: Path | None = None) -> subprocess.Popen:
    """In memory unless `data_dir` is given. The caller stops the returned process."""
    install()
    from jdk4py import JAVA
    if up(port):
        raise SystemExit(f"port {port} is already in use")
    store = ["-inMemory"]
    if data_dir:
        data_dir.mkdir(parents=True, exist_ok=True)
        store = ["-dbPath", str(data_dir)]
    p = subprocess.Popen([str(JAVA), "-Djava.library.path=./DynamoDBLocal_lib", "-jar", "DynamoDBLocal.jar", *store, "-sharedDb", "-port", str(port)],
                         cwd=HOME, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(150):
        if up(port):
            return p
        if p.poll() is not None:
            break
        time.sleep(0.2)
    p.terminate()
    raise SystemExit("DynamoDB Local did not start")


def configure(port: int, env: str = "local", table: str = "wintergrid-local", **extra: str) -> None:
    """Environment for this process and its children. No AWS account is contacted."""
    import os
    os.environ.update({"WINTERGRID_ENV": env, "WINTERGRID_AUTH_MODE": "dev", "WINTERGRID_TABLE": table, "DYNAMODB_ENDPOINT": f"http://127.0.0.1:{port}", **extra})
    for k in ("WINTERGRID_BUCKET", "WINTERGRID_EVENT_BUS", "WINTERGRID_SNS_TOPIC"):
        os.environ.pop(k, None)


class Stack:
    """DynamoDB Local + seeded table + worker process + API process. Use as a context manager."""

    def __init__(self, api_port: int | None = None, db_port: int | None = None, data_dir: Path | None = None, env: str = "local", quiet: bool = True, **extra: str):
        self.api_port, self.db_port, self.data_dir, self.env, self.quiet, self.extra = api_port or free_port(), db_port or free_port(), data_dir, env, quiet, extra
        self.procs: list[subprocess.Popen] = []

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.api_port}/api/v1"

    def __enter__(self) -> "Stack":
        try:
            self.procs.append(start(self.db_port, self.data_dir))
            configure(self.db_port, self.env, **self.extra)
            from backend.app.container import App
            from backend.app.seed import seed
            self.app = App()
            if not self.app.store.exists():
                self.app.store.create_table()
                print(f"Seeded {seed(self.app)} synthetic records")
            out = subprocess.DEVNULL if self.quiet else None
            self.procs.append(subprocess.Popen([sys.executable, "-W", "ignore", "-m", "backend.app.workers.local"], cwd=ROOT, stdout=out, stderr=out))
            self.procs.append(subprocess.Popen([sys.executable, "-W", "ignore", "-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", str(self.api_port), "--no-access-log"],
                                               cwd=ROOT, stdout=out, stderr=out))
            for _ in range(300):
                try:
                    if urllib.request.urlopen(self.url + "/ready", timeout=2).status == 200:
                        return self
                except OSError:
                    if self.procs[-1].poll() is not None:
                        break
                    time.sleep(0.2)
            raise SystemExit("the API did not start; run scripts/start_backend.py to see its log")
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self, *_) -> None:
        for p in reversed(self.procs):
            p.terminate()
        for p in self.procs:
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
