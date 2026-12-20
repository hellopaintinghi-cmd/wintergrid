"""Writes the API contract for the frontend: docs/openapi.json.   python scripts/export_openapi.py"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def contract() -> dict:
    from backend.app.config import Settings
    from backend.app.main import create_api
    return json.loads(json.dumps(create_api(Settings(env="production", auth_mode="cognito", cognito_issuer="https://issuer.example", cognito_client_id="web")).openapi()))


if __name__ == "__main__":
    c = contract()
    (ROOT / "docs/openapi.json").write_text(json.dumps(c, indent=1) + "\n")
    print(f"{sum(len(v) for v in c['paths'].values())} operations written to docs/openapi.json")
