"""Access token verification: Cognito (RS256, JWKS) in production, a local HS256 issuer in development only."""
from __future__ import annotations

import os
import secrets
import time
from pathlib import Path

import jwt

from ..config import Settings
from ..errors import Unauthorized
from ..services.core import ROLES

DEV_ISSUER, DEV_CLIENT = "wintergrid-dev", "wintergrid-dev-client"
REQUIRE = {"require": ["exp", "iat", "iss", "sub"]}


def dev_secret(path: str) -> str:
    """Random per machine, created on first use, never committed (.local/ is git-ignored)."""
    p = Path(path)
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(secrets.token_hex(32))
        except FileExistsError:
            pass
    for _ in range(50):                               # another process may still be writing it
        if len(s := p.read_text()) >= 64:
            return s
        time.sleep(0.02)
    raise RuntimeError(f"{path} is damaged; delete it to create a new development secret")


class Verifier:
    def __init__(self, cfg: Settings):
        self.cfg, self._jwks = cfg, None

    def key(self, token: str) -> tuple[object, str, str, str]:
        """(key, algorithm, issuer, client id). The algorithm is fixed by configuration, never taken from the token."""
        if self.cfg.auth_mode == "dev":
            return dev_secret(self.cfg.dev_secret_file), "HS256", DEV_ISSUER, DEV_CLIENT
        if self._jwks is None:
            self._jwks = jwt.PyJWKClient(f"{self.cfg.cognito_issuer}/.well-known/jwks.json", cache_keys=True, lifespan=3600, timeout=5)
        return self._jwks.get_signing_key_from_jwt(token).key, "RS256", self.cfg.cognito_issuer, self.cfg.cognito_client_id

    def verify(self, token: str) -> dict:
        try:
            key, alg, iss, client = self.key(token)
            c = jwt.decode(token, key, algorithms=[alg], issuer=iss, leeway=30, options={**REQUIRE, "verify_aud": False})
        except jwt.ExpiredSignatureError:
            raise Unauthorized("the access token has expired", code="TOKEN_EXPIRED") from None
        except jwt.PyJWTError:
            raise Unauthorized("the access token is not valid", code="TOKEN_INVALID") from None
        # Cognito access tokens carry client_id instead of aud; ID tokens are refused here.
        if c.get("token_use") != "access" or c.get("client_id") != client:
            raise Unauthorized("this token was not issued for the WinterGrid API", code="TOKEN_INVALID")
        groups = [g for g in c.get("cognito:groups", []) if g in ROLES]
        if len(groups) != 1:
            raise Unauthorized("the account needs exactly one WinterGrid role", code="NO_ROLE")
        return {"sub": c["sub"], "role": groups[0]}


def dev_token(cfg: Settings, sub: str, role: str, ttl_s: int = 8 * 3600, **override) -> str:
    if cfg.auth_mode != "dev" or cfg.env == "production":
        raise RuntimeError("development tokens are disabled")
    t = int(time.time())
    return jwt.encode({"sub": sub, "iss": DEV_ISSUER, "client_id": DEV_CLIENT, "token_use": "access", "cognito:groups": [role], "iat": t, "exp": t + ttl_s, **override},
                      dev_secret(cfg.dev_secret_file), algorithm="HS256")
