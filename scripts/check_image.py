"""Checks without Docker that the Lambda image would be complete: copies exactly what aws/Dockerfile copies into a
read-only folder, hides development packages and runs the engines there.   python scripts/check_image.py"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HIDE = 'import sys\nfor m in ("matplotlib", "seaborn", "uvicorn", "pytest", "jdk4py", "moto", "nbformat"): sys.modules[m] = None\n'
CODE = HIDE + '''
import time, resource
t = time.time()
import backend.app.workers.aws, backend.app.main
from backend.app.services.intelligence import Intelligence
i = Intelligence(); i.opt; load = time.time() - t
p = i.opt.optimize(horizon=24); i.layers(p, None); i.vulnerability_map(); i.forecast_map(24); i.details(p)
w = i.forecasts(live=True)["meta"]
w = w.get("weather_source") or w.get("weather")
mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1e6 if sys.platform == "darwin" else 1e3)
print(f"OK  import and load {load:.1f} s, 24 h plan covers {p.metrics['coverage']:.0%}, live weather source {w['source'] if isinstance(w, dict) else w}, peak memory {mb:.0f} MB")
'''


@contextmanager
def image():
    """The application folder of the image, read-only like on Lambda."""
    tmp = Path(tempfile.mkdtemp())
    app = tmp / "app"
    for src, dst in re.findall(r"^COPY (\S+) (\S+)$", (ROOT / "aws/Dockerfile").read_text(), re.M):
        a, b = ROOT / src, app / dst
        if a.is_dir():
            shutil.copytree(a, b, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            b.mkdir(parents=True, exist_ok=True)
            shutil.copy(a, b)
    subprocess.run(["chmod", "-R", "a-w", str(app)], check=True)
    try:
        yield app
    finally:
        subprocess.run(["chmod", "-R", "u+w", str(app)], check=True)
        shutil.rmtree(tmp)


def run(app: Path, code: str, **env: str) -> int:
    return subprocess.run([sys.executable, "-W", "ignore", "-c", code], cwd=app, env={"PATH": os.environ["PATH"], "HOME": "/nonexistent", "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": tempfile.gettempdir(), **env}).returncode


if __name__ == "__main__":
    with image() as app:
        print(f"application files in the image: {sum(f.stat().st_size for f in app.rglob('*') if f.is_file()) / 1e6:.0f} MB")
        code = run(app, CODE)
    raise SystemExit(code)
