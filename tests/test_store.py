import pytest

from app.ingest import to_row
from app.store import Store


def event(awb: str = "AWB1", **overrides) -> dict:
    base = {
        "ndr_id": f"N-{awb}",
        "awb": awb,
        "brand": "Wakefit",
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "courier_remark": "Phone switched off, no answer at door",
        "attempt_no": 2,
        "attempted_at": "2026-12-18T23:39:04.042Z",
        "payment_mode": "COD",
        "cod_amount": 399,
        "customer": {"name": "Kavya Sharma", "phone": "9167021521", "preferred_language": "hi"},
        "address": {"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
        "items": [{"sku": "SKU8413", "name": "Kurta", "qty": 1}],
        "status": "open",
    }
    return base | overrides


def test_record_ndr_dedupes_on_awb():
    store = Store()
    row = to_row(event())

    assert store.record_ndr(row) is True
    assert store.record_ndr(row) is False
    assert store.ndr("AWB1")["reason_code"] == "CUSTOMER_NOT_REACHABLE"


def test_ndr_row_drops_customer_pii():
    # FR-6.2 nothing the conversation does not need gets stored
    flat = " ".join(str(value) for value in to_row(event()).values())

    assert "Kavya" not in flat
    assert "9167021521" not in flat
    assert "Civil Lines" not in flat
    assert "400013" not in flat


def test_ndr_row_keeps_what_the_agent_needs():
    row = to_row(event())

    assert row["city"] == "Mumbai"
    assert row["language_hint"] == "hi"
    assert row["cod_amount"] == 399


def test_timeline_is_append_only_and_scoped_per_shipment():
    # FR-4.3
    store = Store()
    store.add_timeline("AWB1", "NDR_INGESTED", "CUSTOMER_NOT_REACHABLE")
    store.add_timeline("AWB1", "CONVERSATION_OPENED")
    store.add_timeline("AWB2", "NDR_INGESTED")

    assert [entry["event"] for entry in store.timeline("AWB1")] == [
        "NDR_INGESTED",
        "CONVERSATION_OPENED",
    ]
    assert len(store.timeline("AWB2")) == 1


def test_timeline_detail_is_masked_before_it_is_stored():
    store = Store()
    store.add_timeline("AWB1", "PINCODE_CHECKED", "pincode 400021 for 9167021521")

    detail = store.timeline("AWB1")[0]["detail"]
    assert "400021" not in detail
    assert "9167021521" not in detail
    assert "[redacted-pincode]" in detail
    assert "[redacted-phone]" in detail


def test_store_survives_a_reopen(tmp_path):
    # NFR-7 conversations and timelines must outlive a restart
    path = str(tmp_path / "state" / "app.db")
    store = Store(path)
    store.record_ndr(to_row(event()))
    store.add_timeline("AWB1", "NDR_INGESTED")
    store.close()

    reopened = Store(path)
    assert reopened.ndr("AWB1") is not None
    assert len(reopened.timeline("AWB1")) == 1
    reopened.close()


def test_usage_accumulates_per_conversation():
    # FR-5.6 four LLM calls in one conversation add up to one row
    store = Store()
    store.add_usage("C1", "gpt-4o-mini", 100, 20, 0.01)
    store.add_usage("C1", "gpt-4o-mini", 50, 10, 0.005)

    row = store.usage("C1")
    assert row["prompt_tokens"] == 150
    assert row["completion_tokens"] == 30
    assert row["cost_inr"] == pytest.approx(0.015)
