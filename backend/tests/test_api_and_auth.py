"""API, Auth, RBAC, and Store Tenancy Isolation tests (Spec Phases D & J)."""
from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.auth.security import create_access_token
from app.database import SessionLocal
from app.main import app
from app.models import Store, User

client = TestClient(app)


def _login(email: str, password: str = "kirana123") -> tuple[str, dict]:
    res = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200
    data = res.json()
    return data["access_token"], data["user"]


def test_health_and_ready():
    assert client.get("/health").json()["status"] == "ok"
    r = client.get("/ready")
    assert r.status_code == 200
    assert r.json()["database"] == "ok"


def test_unauthenticated_and_validation():
    assert client.get("/api/v1/inventory/recommendations").status_code == 401
    assert client.get("/api/v1/inventory").status_code == 401
    assert client.get("/api/v1/purchase-orders").status_code == 401

    token, _ = _login("manager@kirana.in")
    headers = {"Authorization": f"Bearer {token}"}

    # 422 empty message
    r_empty = client.post("/api/v1/assistant/chat", json={"message": "   "}, headers=headers)
    assert r_empty.status_code == 422

    # 403 non-owner calling register
    r_reg = client.post(
        "/api/v1/auth/register",
        json={"email": "new@kirana.in", "password": "secret", "role": "employee"},
        headers=headers,
    )
    assert r_reg.status_code == 403


def test_forged_store_id_in_jwt_and_query_is_ignored():
    db = SessionLocal()
    try:
        user_a = db.execute(select(User).where(User.email == "manager@kirana.in")).scalar_one()
        store_b = db.execute(select(Store).where(Store.name == "Indirapuram")).scalar_one()
        assert str(user_a.store_id) != str(store_b.id)

        # Forge a JWT claiming store_b's ID for user_a
        forged_token, _ = create_access_token(
            user_id=str(user_a.id),
            store_id=str(store_b.id),
            role=user_a.role,
        )
    finally:
        db.close()

    res = client.get(
        f"/api/v1/inventory/recommendations?store_id={store_b.id}&event=diwali",
        headers={"Authorization": f"Bearer {forged_token}"},
    )
    assert res.status_code == 200
    data = res.json()
    # Endpoint must scope strictly to user_a's true DB store_id, never store_b
    assert data["store_id"] == str(user_a.store_id)
    assert data["store_id"] != str(store_b.id)
    assert data["count"] >= 1
    assert all(r["reason"] for r in data["recommendations"])
