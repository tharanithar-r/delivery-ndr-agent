from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main
from app.store import Store


def resolve_after(store: Store, conversation_id: str, seconds: int) -> None:
    opened = datetime.fromisoformat(store.conversation(conversation_id)["opened_at"])
    store.update_conversation(
        conversation_id, resolved_at=(opened + timedelta(seconds=seconds)).isoformat()
    )


def test_an_empty_store_reports_zeroes_not_errors():
    metrics = Store().metrics()

    assert metrics["contacted"] == 0
    assert metrics["rescued_pct"] == 0.0
    assert metrics["median_time_to_resolve_s"] is None
    assert metrics["cost_per_rescue_inr"] is None


def test_contacted_resolved_and_rescued():
    # FR-5.5 rescued = reattempt, address fixed or switched to prepaid.
    # An RTO or an opt-out is resolved but not rescued.
    store = Store()
    for cid in ("c1", "c2", "c3"):
        store.open_conversation(cid, f"AWB-{cid}")
    store.update_conversation("c1", status="resolved", outcome="reattempt")
    store.update_conversation("c2", status="resolved", outcome="rto")

    metrics = store.metrics()

    assert metrics["contacted"] == 3
    assert metrics["resolved"] == 2
    assert metrics["rescued"] == 1
    assert metrics["rescued_pct"] == pytest.approx(33.3)


def test_median_time_to_resolve():
    store = Store()
    for cid in ("c1", "c2", "c3"):
        store.open_conversation(cid, f"AWB-{cid}")
        store.update_conversation(cid, status="resolved", outcome="reattempt")
    resolve_after(store, "c1", 30)
    resolve_after(store, "c2", 10)
    resolve_after(store, "c3", 100)

    assert store.metrics()["median_time_to_resolve_s"] == pytest.approx(30.0)


def test_cost_per_rescued_shipment():
    # FR-5.6 the rupee figure comes from recorded token usage, not a claim
    store = Store()
    store.open_conversation("c1", "AWB-1")
    store.update_conversation("c1", status="resolved", outcome="reattempt")
    store.add_usage("c1", "deepseek-flash", 420, 150, 0.05)
    store.add_usage("c1", "deepseek-flash", 400, 120, 0.03)

    metrics = store.metrics()

    assert metrics["cost_inr"] == pytest.approx(0.08)
    assert metrics["cost_per_rescue_inr"] == pytest.approx(0.08)


def test_the_metrics_endpoint(monkeypatch):
    store = Store()
    store.open_conversation("c1", "AWB-1")
    store.update_conversation("c1", status="resolved", outcome="address_update")
    monkeypatch.setattr(main, "_store", store)

    body = TestClient(main.app).get("/api/metrics").json()

    assert body["contacted"] == 1
    assert body["rescued_pct"] == pytest.approx(100.0)


def test_the_guardrails_page_is_served(monkeypatch):
    monkeypatch.setattr(main, "_store", Store())

    response = TestClient(main.app).get("/guardrails")

    assert response.status_code == 200
    # the page itself now lives in the React app; the content is checked
    # against its source so the rules cannot be dropped silently
    source = (
        Path(__file__).resolve().parent.parent / "frontend" / "src" / "pages" / "GuardrailsPage.tsx"
    ).read_text()
    assert "Guardrails" in source
    assert "to_llm_context" in source


def test_the_channel_cost_is_part_of_the_spend(monkeypatch):
    # FR-5.6 model usage plus a flat per-message channel cost
    monkeypatch.setenv("CHANNEL_COST_INR", "1.0")
    store = Store()
    store.open_conversation("c1", "AWB-1")
    store.update_conversation("c1", status="resolved", outcome="reattempt")
    store.add_usage("c1", "deepseek-flash", 420, 150, 0.05)
    store.add_message("c1", "agent", "opening")
    store.add_message("c1", "customer", "hello")
    store.add_message("c1", "agent", "shall I book?")
    store.add_message("c1", "ops", "a note from the desk")

    metrics = store.metrics()

    assert metrics["channel_cost_inr"] == pytest.approx(3.0), "three outbound messages"
    assert metrics["model_cost_inr"] == pytest.approx(0.05)
    assert metrics["cost_inr"] == pytest.approx(3.05)
    assert metrics["cost_per_rescue_inr"] == pytest.approx(3.05)


def test_the_channel_rate_has_a_documented_default(monkeypatch):
    monkeypatch.delenv("CHANNEL_COST_INR", raising=False)
    store = Store()

    assert store.channel_cost_inr() == pytest.approx(0.10)


def test_a_bad_channel_rate_falls_back_instead_of_breaking_metrics(monkeypatch):
    monkeypatch.setenv("CHANNEL_COST_INR", "not-a-number")
    store = Store()

    assert store.channel_cost_inr() == pytest.approx(0.10)
