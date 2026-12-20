import time

import jwt
import pytest
from conftest import C, OP, SH
from cryptography.hazmat.primitives.asymmetric import rsa

from backend.app.auth.tokens import Verifier, dev_secret
from backend.app.config import Settings
from backend.app.errors import Unauthorized


def code(r):
    return r.json()["error"]["code"]


def test_valid_token(api):
    r = api(OP, "GET", "/auth/me", expect=200).json()
    assert (r["role"], r["centre_id"]) == ("centre_operator", "DC01")


def test_missing_garbage_and_expired_tokens(api):
    r = api(None, "GET", "/auth/me", expect=401)
    assert code(r) == "TOKEN_MISSING" and r.headers["www-authenticate"] == "Bearer"
    assert code(api(None, "GET", "/zones", token="abc.def.ghi", expect=401)) == "TOKEN_INVALID"
    assert code(api(None, "GET", "/zones", token=api.token(C, exp=int(time.time()) - 60), expect=401)) == "TOKEN_EXPIRED"


@pytest.mark.parametrize("bad", [{"iss": "https://evil.example"}, {"client_id": "other-app"}, {"token_use": "id"}, {"cognito:groups": []}, {"cognito:groups": ["admin"]}, {"cognito:groups": ["coordinator", "volunteer"]}])
def test_wrong_claims_are_refused(api, bad):
    api(None, "GET", "/auth/me", token=api.token(C, **bad), expect=401)


def test_forged_signature_and_alg_none(api, app):
    claims = jwt.decode(api.token(C), options={"verify_signature": False})
    api(None, "GET", "/auth/me", token=jwt.encode(claims, "x" * 64, algorithm="HS256"), expect=401)
    api(None, "GET", "/auth/me", token=jwt.encode(claims, None, algorithm="none"), expect=401)


def test_role_in_token_must_match_registered_role(api):
    r = api(None, "GET", "/auth/me", token=api.token(OP, role="coordinator"), expect=403)
    assert code(r) == "ROLE_MISMATCH"
    assert code(api(None, "GET", "/auth/me", token=api.token("dev-stranger", role="coordinator"), expect=403)) == "USER_NOT_REGISTERED"


V = "dev-volunteer-V002"
DENIED = [(OP, "POST", "/optimization/jobs", {}), (V, "POST", "/optimization/jobs", {}), (SH, "GET", "/plans", None), (V, "GET", "/audit", None), (OP, "GET", "/shortages", None),
          (SH, "GET", "/volunteers/me/assignments", None), (OP, "POST", "/reallocation/jobs", {"reason": "because"}), (V, "POST", "/scenarios", {"scenario": {}}), (SH, "GET", "/assignments/available", None),
          # other organisations
          (OP, "POST", "/centres/DC02/donations", {"items": {"blankets": 5}}), (OP, "PATCH", "/centres/DC02/inventory", {"resource": "blankets", "action": "damage", "quantity": 1, "reason": "test"}),
          (OP, "GET", "/centres/DC02/assignments", None), (SH, "PATCH", "/shelters/SH02", {"current_occupancy": 1, "expected_version": 1}), (SH, "POST", "/shelters/SH02/requests", {"resource": "blankets", "quantity": 5}),
          (SH, "PATCH", "/requests/REQ-SH02-seed-blankets", {"expected_version": 1, "requested_quantity": 1}), (SH, "GET", "/shelters/SH02/deliveries", None), (SH, "POST", "/centres/DC01/donations", {"items": {"blankets": 5}})]


@pytest.mark.parametrize("user,method,path,body", DENIED)
def test_role_and_organisation_boundaries(api, user, method, path, body):
    assert code(api(user, method, path, body, expect=403)) == "FORBIDDEN"


def test_operator_cannot_reserve_elsewhere(api):
    api(OP, "POST", "/reservations", {"centre_id": "DC02", "items": {"blankets": 1}}, key="cross-org-1", expect=403)


def test_reduced_views(api):
    assert set(api(V, "GET", "/centres/DC01/inventory").json()["items"][0]) == {"centre_id", "resource", "available", "updated_at"}
    assert "reserved" in api(OP, "GET", "/centres/DC01/inventory").json()["items"][0]
    assert "requests" not in api(SH, "GET", "/shelters/SH02").json() and "requests" in api(SH, "GET", "/shelters/SH01").json()


def test_development_auth_is_impossible_in_production(monkeypatch):
    with pytest.raises(RuntimeError, match="development authentication"):
        Settings(env="production", auth_mode="dev")
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "f")
    with pytest.raises(RuntimeError, match="development authentication"):
        Settings(env="local", auth_mode="dev")


def test_production_settings_fail_closed(monkeypatch):
    for k in ("WINTERGRID_ENV", "WINTERGRID_AUTH_MODE", "COGNITO_ISSUER", "COGNITO_CLIENT_ID"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(RuntimeError, match="COGNITO"):
        Settings()
    with pytest.raises(RuntimeError, match="CORS"):
        Settings(env="local", auth_mode="dev", cors_origins=("*",))


def test_no_dev_token_route_in_cognito_mode():
    from backend.app.main import create_api
    paths = create_api(Settings(env="production", auth_mode="cognito", cognito_issuer="https://i", cognito_client_id="c")).openapi()["paths"]
    assert "/api/v1/dev/token" not in paths and "/api/v1/plans" in paths


def test_secret_is_private_and_random(tmp_path):
    a, b = dev_secret(str(tmp_path / "a")), dev_secret(str(tmp_path / "b"))
    assert a != b and (tmp_path / "a").stat().st_mode & 0o077 == 0


def test_cognito_verification(monkeypatch):
    """Same code path as production, with a generated RSA key in place of the downloaded JWKS key."""
    iss, rs = "https://cognito-idp.ap-south-1.amazonaws.com/pool", rsa.generate_private_key(65537, 2048)
    v = Verifier(Settings(env="production", auth_mode="cognito", cognito_issuer=iss, cognito_client_id="web"))

    class Keys:
        def get_signing_key_from_jwt(self, t):
            return type("K", (), {"key": rs.public_key()})
    v._jwks = Keys()
    t = int(time.time())
    good = {"sub": "u1", "iss": iss, "client_id": "web", "token_use": "access", "cognito:groups": ["volunteer"], "iat": t, "exp": t + 60}
    assert v.verify(jwt.encode(good, rs, algorithm="RS256")) == {"sub": "u1", "role": "volunteer"}
    for bad in ({"exp": t - 99}, {"iss": "x"}, {"client_id": "x"}, {"token_use": "id"}):
        with pytest.raises(Unauthorized):
            v.verify(jwt.encode(good | bad, rs, algorithm="RS256"))
    with pytest.raises(Unauthorized):                      # algorithm confusion: HS256 instead of RS256
        v.verify(jwt.encode(good, "k" * 64, algorithm="HS256"))
