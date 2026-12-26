import pytest

from app.ingest import poll_once
from app.store import Store


def event(awb: str) -> dict:
    return {
        "awb": awb,
        "ndr_id": f"N-{awb}",
        "brand": "boAt",
        "reason_code": "ADDRESS_ISSUE",
        "courier_remark": "Pincode mismatch",
        "attempt_no": 1,
        "attempted_at": "2026-12-18T00:00:00Z",
        "payment_mode": "COD",
        "cod_amount": 100,
        "customer": {"name": "Kavya Sharma", "phone": "9167021521", "preferred_language": "hi"},
        "address": {"line1": "108, Civil Lines", "city": "Pune", "pincode": "411001"},
        "items": [],
        "status": "open",
    }


class FakeClient:
    def __init__(self, events: list[dict]) -> None:
        self.events = events
        self.calls = 0

    async def list_ndr(self, **_):
        self.calls += 1
        for item in self.events:
            yield item


@pytest.mark.anyio
async def test_poll_once_stores_new_events_and_skips_the_ones_already_seen():
    # FR-2.7 polling is the source of truth, so a second pass must add nothing
    store = Store()
    client = FakeClient([event("AWB1"), event("AWB2")])

    assert await poll_once(client, store) == 2
    assert await poll_once(client, store) == 0
    assert store.ndr("AWB1") is not None


@pytest.mark.anyio
async def test_poll_once_opens_a_timeline_for_each_new_event():
    # FR-4.3
    store = Store()
    await poll_once(FakeClient([event("AWB1")]), store)

    entries = store.timeline("AWB1")
    assert [entry["event"] for entry in entries] == ["NDR_INGESTED"]
    assert entries[0]["detail"] == "ADDRESS_ISSUE"
