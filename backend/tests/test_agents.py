"""LangGraph agent tool signature, 5 scripted queries, logging, and number grounding tests (Spec Phase E)."""
from __future__ import annotations

import inspect
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.agents import tools as agent_tools
from app.database import SessionLocal
from app.main import app
from app.models import AgentLog, PurchaseOrder

client = TestClient(app)


def _auth_headers() -> dict[str, str]:
    res = client.post("/api/v1/auth/login", json={"email": "owner@kirana.in", "password": "kirana123"})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_tools_never_accept_store_id():
    for fn in (
        agent_tools.get_stock,
        agent_tools.forecast_demand,
        agent_tools.get_sales_history,
        agent_tools.get_supplier_details,
        agent_tools.calculate_reorder,
        agent_tools.get_low_stock_items,
        agent_tools.draft_purchase_order,
        agent_tools.search_documents,
    ):
        sig = inspect.signature(fn)
        assert "store_id" not in sig.parameters, f"{fn.__name__} must not accept store_id"


def test_five_scripted_agent_queries_and_grounding():
    headers = _auth_headers()

    # 1. Diwali reorder query -> >=4 AgentLog rows, ending in calculate_reorder tool call
    r1 = client.post(
        "/api/v1/assistant/chat",
        json={"message": "What should I reorder before Diwali?"},
        headers=headers,
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["intent"] == "reorder"
    assert d1["ungrounded_numbers"] == []
    assert len(d1["recommendations"]) >= 1

    db = SessionLocal()
    try:
        logs = db.execute(
            select(AgentLog)
            .where(AgentLog.trace_id == d1["trace_id"])
            .order_by(AgentLog.created_at.asc())
        ).scalars().all()
        tool_logs = [l for l in logs if l.tool is not None]
        assert len(logs) >= 4
        assert tool_logs[-1].tool == "calculate_reorder"
    finally:
        db.close()

    # 2. Low-stock query
    r2 = client.post(
        "/api/v1/assistant/chat",
        json={"message": "What are my low-stock items right now?"},
        headers=headers,
    )
    assert r2.status_code == 200
    assert r2.json()["ungrounded_numbers"] == []

    # 3. Forecast query
    r3 = client.post(
        "/api/v1/assistant/chat",
        json={"message": "Forecast demand for P001"},
        headers=headers,
    )
    assert r3.status_code == 200
    d3 = r3.json()
    assert d3["intent"] == "forecast"
    assert len(d3["forecast_results"]) >= 1
    assert d3["ungrounded_numbers"] == []

    # 4. Supplier info query
    r4 = client.post(
        "/api/v1/assistant/chat",
        json={"message": "Show supplier details and MOQ for P001"},
        headers=headers,
    )
    assert r4.status_code == 200
    assert r4.json()["intent"] == "supplier-info"
    assert r4.json()["ungrounded_numbers"] == []

    # 5. Draft PO query
    r5 = client.post(
        "/api/v1/assistant/chat",
        json={"message": "Draft a purchase order for P001"},
        headers=headers,
    )
    assert r5.status_code == 200
    d5 = r5.json()
    assert d5["intent"] == "draft-PO"
    assert d5["purchase_order"] is not None
    assert d5["purchase_order"]["status"] == "pending_approval"
    assert d5["ungrounded_numbers"] == []

    # Clean up drafted test PO by rejecting it
    po_id = d5["purchase_order"]["po_id"]
    rej = client.post(f"/api/v1/purchase-orders/{po_id}/reject", json={"comment": "pytest cleanup"}, headers=headers)
    assert rej.status_code == 200
