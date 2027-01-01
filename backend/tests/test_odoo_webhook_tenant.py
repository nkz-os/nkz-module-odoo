"""POST /api/odoo/webhook/odoo acts only on the caller's own tenant."""

import time
from unittest.mock import patch

import jwt as pyjwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import settings
from app.middleware.auth import JWTAuthMiddleware
from app.routers import webhook

ISSUER = "https://auth.example.com/auth/realms/nekazari"


@pytest.fixture(autouse=True)
def _issuer(monkeypatch):
    monkeypatch.setattr(settings, "KEYCLOAK_PUBLIC_URL", "https://auth.example.com/auth")


@pytest.fixture
def call(rsa_keys, mock_jwks_client):
    built: list[str] = []

    class _Sync:
        def __init__(self, tenant_id):
            built.append(tenant_id)

        async def sync_odoo_to_ngsi(self, model, record_id):
            return None

    app = FastAPI()
    app.add_middleware(JWTAuthMiddleware)
    app.include_router(webhook.router, prefix="/api/odoo/webhook")

    def _call(body, tenant="tenant-a"):
        now = int(time.time())
        token = pyjwt.encode(
            {"iss": ISSUER, "sub": "user-1", "iat": now, "exp": now + 300, "tenant_id": tenant},
            rsa_keys[0], algorithm="RS256", headers={"kid": "test-key-1"},
        )
        with patch("app.middleware.auth.get_jwks_client", return_value=mock_jwks_client), \
             patch.object(webhook, "NgsildSyncService", _Sync):
            r = TestClient(app).post(
                "/api/odoo/webhook/odoo", json=body, headers={"Authorization": f"Bearer {token}"}
            )
        return r, built

    return _call


EVENT = {"event": "record.write", "model": "product.template", "record_id": 7}


def test_own_database_syncs_for_the_callers_tenant(call):
    r, built = call({**EVENT, "database": "nkz_odoo_tenant-a"})
    assert r.status_code == 200 and built == ["tenant-a"]


def test_without_database_uses_the_callers_tenant(call):
    r, built = call(EVENT)
    assert r.status_code == 200 and built == ["tenant-a"]


@pytest.mark.parametrize("db", ["nkz_odoo_tenant-b", "tenant-b", ""])
def test_another_tenants_database_is_403_and_nothing_syncs(call, db):
    r, built = call({**EVENT, "database": db})
    assert r.status_code == 403 and built == []
