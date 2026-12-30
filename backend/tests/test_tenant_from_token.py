"""The tenant comes from the validated token; a header may only repeat it."""

import time
from unittest.mock import patch

import jwt as pyjwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.config import settings
from app.middleware.auth import JWTAuthMiddleware, get_current_tenant

ISSUER = "https://auth.example.com/auth/realms/nekazari"


@pytest.fixture(autouse=True)
def _issuer(monkeypatch):
    monkeypatch.setattr(settings, "KEYCLOAK_PUBLIC_URL", "https://auth.example.com/auth")


def _token(private_pem, **claims):
    now = int(time.time())
    body = {"iss": ISSUER, "sub": "user-1", "iat": now, "exp": now + 300, **claims}
    return pyjwt.encode(body, private_pem, algorithm="RS256", headers={"kid": "test-key-1"})


@pytest.fixture
def call(rsa_keys, mock_jwks_client):
    seen: list[str] = []
    app = FastAPI()
    app.add_middleware(JWTAuthMiddleware)

    @app.get("/api/odoo/whoami")
    def whoami(tenant_id: str = Depends(get_current_tenant)):
        seen.append(tenant_id)
        return {"tenant": tenant_id}

    def _call(claims, headers=None):
        token = _token(rsa_keys[0], **claims)
        with patch("app.middleware.auth.get_jwks_client", return_value=mock_jwks_client):
            r = TestClient(app).get(
                "/api/odoo/whoami", headers={"Authorization": f"Bearer {token}", **(headers or {})}
            )
        return r, seen

    return _call


def test_tenant_from_the_token_without_header(call):
    r, seen = call({"tenant_id": "tenant-a"})
    assert r.status_code == 200 and seen == ["tenant-a"]


@pytest.mark.parametrize("header", ["tenant-a", "Tenant-A", " tenant-a "])
def test_header_naming_the_same_tenant_is_accepted(call, header):
    """Negative control: the gateway's header (same tenant, any spelling) keeps working."""
    r, seen = call({"tenant_id": "tenant-a"}, {"X-Tenant-ID": header})
    assert r.status_code == 200 and seen == ["tenant-a"]


def test_header_naming_another_tenant_is_403_and_the_route_never_runs(call):
    r, seen = call({"tenant_id": "tenant-a"}, {"X-Tenant-ID": "tenant-b"})
    assert r.status_code == 403
    assert seen == []


@pytest.mark.parametrize("header", ["x", "tenant-a,tenant-b"])
def test_unusable_header_is_not_a_match(call, header):
    r, seen = call({"tenant_id": "tenant-a"}, {"X-Tenant-ID": header})
    assert r.status_code == 403 and seen == []


@pytest.mark.parametrize("header", ["", "   "])
def test_empty_header_names_no_tenant(call, header):
    r, seen = call({"tenant_id": "tenant-a"}, {"X-Tenant-ID": header})
    assert r.status_code == 200 and seen == ["tenant-a"]


def test_token_without_tenant_never_takes_the_header(call):
    r, seen = call({}, {"X-Tenant-ID": "tenant-b"})
    assert r.status_code == 400
    assert seen == []


@pytest.mark.parametrize("claims", [
    {"tenant-id": "tenant-a"},
    {"resource_access": {"nekazari-api": {"tenant_id": "tenant-a"}}},
    {"tenant_id": "Tenant-A"},
])
def test_other_claim_shapes_give_the_normalized_tenant(call, claims):
    r, seen = call(claims)
    assert r.status_code == 200 and seen == ["tenant-a"]
