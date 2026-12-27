import json

import httpx
import pytest
from conftest import make_client

from app.tms import TmsError, idempotency_key


class FakeTms:
    """In-memory TMS with a scripted failure mode per POST.

    Models the two behaviours that matter for FR-2.4 to FR-2.6: a write that
    lands but whose response never arrives, and dedupe on Idempotency-Key.
    """

    def __init__(self) -> None:
        self.shipments: dict[str, dict] = {}
        self.posts: list[httpx.Request] = []
        self.modes: list[str] = []
        self.applied_keys: set[str] = set()

    def seed(self, awb: str, **state) -> dict:
        self.shipments[awb] = {
            "awb": awb,
            "status": "NDR",
            "next_attempt": None,
            "opted_out": False,
            "payment_mode": "COD",
            "address": {"line1": "1 Old Road", "city": "Mumbai", "pincode": "400001"},
            "timeline": [{"event": "DELIVERY_FAILED"}],
        } | state
        return self.shipments[awb]

    def events(self, awb: str) -> list[str]:
        return [event["event"] for event in self.shipments[awb]["timeline"]]

    def _apply(self, awb: str, endpoint: str, body: dict) -> None:
        shipment = self.shipments[awb]
        if endpoint == "reattempt":
            shipment["next_attempt"] = {"date": body["date"], "slot": body["slot"]}
            shipment["status"] = "REATTEMPT_SCHEDULED"
            shipment["timeline"].append({"event": "REATTEMPT_SCHEDULED"})
        elif endpoint == "address":
            shipment["address"] = {
                "line1": body["line1"],
                "landmark": body["landmark"],
                "city": body["city"],
                "pincode": body["pincode"],
            }
            shipment["timeline"].append({"event": "ADDRESS_UPDATED"})
        elif endpoint == "payment-mode":
            shipment["payment_mode"] = "PREPAID_PENDING"
            shipment["timeline"].append({"event": "PAYMENT_LINK_SENT"})
        elif endpoint == "rto":
            shipment["status"] = "RTO_CONFIRMED"
            shipment["timeline"].append({"event": "RTO_CONFIRMED"})
        elif endpoint == "opt-out":
            shipment["opted_out"] = True
            shipment["timeline"].append({"event": "CUSTOMER_OPTED_OUT"})

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            awb = request.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json=self.shipments[awb])

        self.posts.append(request)
        awb, endpoint = request.url.path.split("/")[3], request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content or b"{}")
        key = request.headers.get("idempotency-key")
        mode = self.modes.pop(0) if self.modes else "ok"

        if mode == "422":
            return httpx.Response(
                422, json={"error": {"code": "SUNDAY", "message": "No deliveries on Sunday"}}
            )
        # the TMS dedupes on Idempotency-Key, and only if one was sent
        if key and key in self.applied_keys:
            return httpx.Response(200, json=self.shipments[awb])
        if mode == "lost-before-apply":
            raise httpx.ReadTimeout("response lost", request=request)
        if mode == "empty-200-before-apply":
            return httpx.Response(200, content=b"")

        self._apply(awb, endpoint, body)
        if key:
            self.applied_keys.add(key)

        if mode == "lost-after-apply":
            raise httpx.ReadTimeout("response lost", request=request)
        if mode == "500-after-apply":
            return httpx.Response(500, json={"error": {"code": "INTERNAL"}})
        if mode == "empty-200-after-apply":
            return httpx.Response(200, content=b"")
        return httpx.Response(200, json=self.shipments[awb])


def test_idempotency_key_is_derived_from_intent_not_chance():
    # FR-2.4
    intent = {"date": "2026-12-28", "slot": "morning", "note": ""}
    reworded = {"date": "2026-12-28", "slot": "evening", "note": ""}

    first = idempotency_key("key-a", "A1", "reattempt", intent)
    again = idempotency_key("key-a", "A1", "reattempt", {**intent, "note": "reworded"})

    assert first == again, "a reworded note is the same intent and must reuse the key"
    assert first != idempotency_key("key-a", "A1", "reattempt", reworded), "new slot, new intent"
    assert first != idempotency_key("key-b", "A1", "reattempt", intent), "tenants must not collide"


@pytest.mark.anyio
async def test_reattempt_writes_once_and_carries_an_idempotency_key():
    tms = FakeTms()
    tms.seed("A1")
    client = make_client(tms.handler)

    result = await client.reattempt("A1", "2026-12-28", "morning")

    assert result.status == "applied"
    assert len(tms.posts) == 1
    assert tms.posts[0].url.path == "/v1/shipments/A1/reattempt"
    assert tms.posts[0].headers["idempotency-key"] == result.idempotency_key
    assert tms.shipments["A1"]["next_attempt"] == {"date": "2026-12-28", "slot": "morning"}


@pytest.mark.anyio
async def test_lost_response_after_the_write_landed_is_reconciled():
    # FR-2.5 the case the brief warns about: the write succeeded, the reply did not arrive
    tms = FakeTms()
    tms.seed("A1")
    tms.modes = ["lost-after-apply"]
    client = make_client(tms.handler)

    result = await client.reattempt("A1", "2026-12-28", "morning")

    assert result.status == "reconciled"
    assert len(tms.posts) == 1, "a write that already landed must not be posted a second time"
    assert tms.events("A1").count("REATTEMPT_SCHEDULED") == 1


@pytest.mark.anyio
async def test_500_after_the_write_landed_is_reconciled():
    # FR-2.5 a 5xx is not proof that the write failed
    tms = FakeTms()
    tms.seed("A1")
    tms.modes = ["500-after-apply"]
    client = make_client(tms.handler)

    result = await client.reattempt("A1", "2026-12-28", "morning")

    assert result.status == "reconciled"
    assert len(tms.posts) == 1
    assert tms.events("A1").count("REATTEMPT_SCHEDULED") == 1


@pytest.mark.anyio
async def test_retry_after_a_lost_response_reuses_the_same_key():
    # FR-2.4 a transport failure where the write never reached the TMS
    tms = FakeTms()
    tms.seed("A1")
    tms.modes = ["lost-before-apply"]
    client = make_client(tms.handler)

    result = await client.reattempt("A1", "2026-12-28", "morning")

    assert result.status == "applied"
    assert len(tms.posts) == 2
    keys = {post.headers["idempotency-key"] for post in tms.posts}
    assert len(keys) == 1, "the retry must reuse the key so the TMS can dedupe it"


@pytest.mark.anyio
async def test_replaying_a_landed_write_is_deduped_by_the_tms():
    # FR-4.4 the end-to-end idempotency guarantee
    tms = FakeTms()
    tms.seed("A1")
    client = make_client(tms.handler)

    await client.reattempt("A1", "2026-12-28", "morning")
    tms.shipments["A1"]["next_attempt"] = None  # pretend the read-back showed nothing yet
    await client.reattempt("A1", "2026-12-28", "morning")

    assert tms.events("A1").count("REATTEMPT_SCHEDULED") == 1


@pytest.mark.anyio
async def test_reattempt_refuses_to_overwrite_a_different_booking():
    # FR-2.6 the TMS overwrites happily, so this guard is the only protection
    tms = FakeTms()
    tms.seed(
        "A1",
        next_attempt={"date": "2026-12-28", "slot": "morning"},
        status="REATTEMPT_SCHEDULED",
    )
    client = make_client(tms.handler)

    result = await client.reattempt("A1", "2026-12-29", "evening")

    assert result.status == "conflict"
    assert tms.posts == [], "a conflicting re-attempt must never be written"
    assert tms.shipments["A1"]["next_attempt"] == {"date": "2026-12-28", "slot": "morning"}


@pytest.mark.anyio
async def test_reattempt_is_a_no_op_when_the_same_slot_is_already_booked():
    tms = FakeTms()
    tms.seed("A1", next_attempt={"date": "2026-12-28", "slot": "morning"})
    client = make_client(tms.handler)

    result = await client.reattempt("A1", "2026-12-28", "morning")

    assert result.status == "reconciled"
    assert tms.posts == []


@pytest.mark.anyio
async def test_replace_moves_a_booking_the_conversation_made_itself():
    # FR-2.6 the customer changed their mind after we booked
    tms = FakeTms()
    tms.seed(
        "A1",
        next_attempt={"date": "2026-12-28", "slot": "morning"},
        status="REATTEMPT_SCHEDULED",
    )
    client = make_client(tms.handler)

    result = await client.reattempt("A1", "2026-12-29", "evening", replace=True)

    assert result.status == "applied"
    assert len(tms.posts) == 1
    assert tms.shipments["A1"]["next_attempt"] == {"date": "2026-12-29", "slot": "evening"}


@pytest.mark.anyio
async def test_replace_key_supersedes_the_previous_booking():
    # moving A to B and back to A must not regenerate the key of the first
    # write, or the TMS would replay its cached 200 instead of applying it
    tms = FakeTms()
    tms.seed(
        "A1",
        next_attempt={"date": "2026-12-29", "slot": "evening"},
        status="REATTEMPT_SCHEDULED",
    )
    client = make_client(tms.handler)

    result = await client.reattempt("A1", "2026-12-28", "morning", replace=True)

    plain_write = idempotency_key(
        "test-key", "A1", "reattempt", {"date": "2026-12-28", "slot": "morning", "note": ""}
    )
    assert result.status == "applied"
    assert result.idempotency_key != plain_write


@pytest.mark.anyio
async def test_address_update_uses_the_address_endpoint():
    tms = FakeTms()
    tms.seed("A1")
    client = make_client(tms.handler)

    result = await client.update_address(
        "A1", "Flat 302, Shanti Apartments", "SBI ATM", "Bengaluru", "560038"
    )

    assert result.status == "applied"
    assert tms.posts[0].url.path == "/v1/shipments/A1/address"
    assert tms.shipments["A1"]["address"]["landmark"] == "SBI ATM"


@pytest.mark.anyio
async def test_prepaid_lost_response_is_reconciled_through_prepaid_pending():
    # the TMS parks the shipment at PREPAID_PENDING, not PREPAID
    tms = FakeTms()
    tms.seed("A1")
    tms.modes = ["lost-after-apply"]
    client = make_client(tms.handler)

    result = await client.switch_to_prepaid("A1")

    assert result.status == "reconciled"
    assert tms.shipments["A1"]["payment_mode"] == "PREPAID_PENDING"


@pytest.mark.anyio
async def test_confirm_rto_uses_the_rto_endpoint():
    tms = FakeTms()
    tms.seed("A1")
    client = make_client(tms.handler)

    result = await client.confirm_rto("A1", "customer refused")

    assert result.status == "applied"
    assert tms.posts[0].url.path == "/v1/shipments/A1/rto"
    assert tms.shipments["A1"]["status"] == "RTO_CONFIRMED"


@pytest.mark.anyio
async def test_opt_out_uses_the_opt_out_endpoint():
    tms = FakeTms()
    tms.seed("A1")
    client = make_client(tms.handler)

    result = await client.opt_out("A1")

    assert result.status == "applied"
    assert tms.posts[0].url.path == "/v1/shipments/A1/opt-out"
    assert tms.shipments["A1"]["opted_out"] is True


@pytest.mark.anyio
async def test_a_rejected_write_raises_and_is_not_retried():
    # the TMS answers 422 SUNDAY / BAD_DATE and applies nothing
    tms = FakeTms()
    tms.seed("A1")
    tms.modes = ["422"]
    client = make_client(tms.handler)

    with pytest.raises(TmsError) as caught:
        await client.reattempt("A1", "2026-12-27", "evening")

    assert caught.value.status == 422
    assert caught.value.code == "SUNDAY"
    assert len(tms.posts) == 1


@pytest.mark.anyio
async def test_two_concurrent_reattempts_for_one_parcel_cannot_both_book():
    # P0 from the phase 3 report: both callers read an empty next_attempt and
    # both write. The await in the handler is what lets the reads overlap.
    import asyncio

    tms = FakeTms()
    tms.seed("A1")

    async def handler(request):
        await asyncio.sleep(0)
        return tms.handler(request)

    client = make_client(handler)
    first, second = await asyncio.gather(
        client.reattempt("A1", "2026-12-28", "morning"),
        client.reattempt("A1", "2026-12-28", "evening"),
    )

    assert len(tms.posts) == 1, "one parcel, one booking"
    assert sorted([first.status, second.status]) == ["applied", "conflict"]
    assert tms.events("A1").count("REATTEMPT_SCHEDULED") == 1
    assert tms.shipments["A1"]["next_attempt"]["slot"] == "morning"


@pytest.mark.anyio
async def test_a_committed_write_with_an_empty_body_is_reconciled():
    tms = FakeTms()
    tms.seed("A1")
    tms.modes = ["empty-200-after-apply"]
    client = make_client(tms.handler)

    result = await client.confirm_rto("A1", "customer refused")

    assert result.status == "reconciled"
    assert len(tms.posts) == 1, "the read-back settled it, no second POST"
    assert tms.shipments["A1"]["status"] == "RTO_CONFIRMED"


@pytest.mark.anyio
async def test_an_uncommitted_write_with_an_empty_body_retries_then_raises():
    tms = FakeTms()
    tms.seed("A1")
    tms.modes = ["empty-200-before-apply"] * 4
    client = make_client(tms.handler)

    with pytest.raises(TmsError) as caught:
        await client.confirm_rto("A1", "customer refused")

    assert caught.value.code == "BAD_RESPONSE"
    assert len(tms.posts) == 4, "retried with the same key, then gave up"
    keys = {post.headers["idempotency-key"] for post in tms.posts}
    assert len(keys) == 1, "every retry carried the same idempotency key"


@pytest.mark.anyio
async def test_a_malformed_get_body_is_a_typed_error_not_a_decode_error():
    tms = FakeTms()
    tms.seed("A1")

    def handler(request):
        return httpx.Response(200, content=b"")

    client = make_client(handler)

    with pytest.raises(TmsError) as caught:
        await client.get_shipment("A1")

    assert caught.value.code == "BAD_RESPONSE"
