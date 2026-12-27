import json
from datetime import date

import httpx
import pytest
from conftest import FakeClock
from fastapi.testclient import TestClient

from app import main
from app.llm import LlmClient
from app.pricing import Pricing
from app.store import Store
from app.tms import RateLimiter, TmsClient

TODAY = date(2026, 12, 28)

NDR = {
    "ndr_id": "N1",
    "awb": "AWB1",
    "brand": "Wakefit",
    "reason_code": "CUSTOMER_NOT_REACHABLE",
    "courier_remark": "Phone switched off, no answer at door",
    "attempt_no": 2,
    "attempted_at": "2026-12-18T00:00:00Z",
    "payment_mode": "COD",
    "cod_amount": 399,
    "customer": {"name": "Kavya Sharma", "phone": "9167021521", "preferred_language": "en"},
    "address": {"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
    "items": [],
    "status": "open",
}


class FakeTms:
    def __init__(self) -> None:
        self.shipment = {
            "awb": "AWB1",
            "status": "NDR",
            "next_attempt": None,
            "opted_out": False,
            "payment_mode": "COD",
            "address": {"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
            "timeline": [{"event": "DELIVERY_FAILED"}],
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/ndr":
            wanted = request.url.params.get("awb")
            data = [NDR] if wanted in (None, "AWB1") else []
            return httpx.Response(
                200,
                json={
                    "data": data,
                    "page": 1,
                    "per_page": 50,
                    "total": len(data),
                    "next_page": None,
                },
            )
        if path.startswith("/v1/pincodes/"):
            return httpx.Response(
                200,
                json={"pincode": path.rsplit("/", 1)[-1], "valid": True, "serviceable": True},
            )
        if path.startswith("/v1/shipments/"):
            if request.method == "POST" and path.endswith("/reattempt"):
                body = json.loads(request.content)
                self.shipment["next_attempt"] = {"date": body["date"], "slot": body["slot"]}
                self.shipment["status"] = "REATTEMPT_SCHEDULED"
            return httpx.Response(200, json=self.shipment)
        return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})


def make_tms(clock) -> TmsClient:
    fake = FakeTms()
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(fake.handler), base_url="https://tms.test"
    )
    client = TmsClient(
        "test-key",
        base_url="https://tms.test",
        http=http,
        limiter=RateLimiter(30, clock=clock, sleep=clock.sleep),
        sleep=clock.sleep,
        rng=lambda: 0.0,
    )
    client.fake = fake
    return client


def make_llm(replies: list[str], clock) -> LlmClient:
    queue = list(replies)

    def handler(request):
        payload = json.loads(request.content)
        if "response_format" in payload:
            # the classification call
            text = queue.pop(0) if queue else '{"intent": "unknown"}'
        else:
            # the rephrase call. Feed it something unusable so the
            # deterministic wording stands; the rephrase itself is covered in
            # tests/test_voice.py.
            text = '{"unusable": true}'
        return httpx.Response(
            200,
            json={
                "model": "gpt-4o-mini",
                "choices": [{"message": {"role": "assistant", "content": text}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return LlmClient(
        "https://llm.test/v1",
        "k",
        "gpt-4o-mini",
        http=http,
        pricing=Pricing(catalogue={}, usd_inr=90.0),
        sleep=clock.sleep,
        rng=lambda: 0.0,
    )


@pytest.fixture
def wired(monkeypatch):
    clock = FakeClock()
    tms = make_tms(clock)

    def wire(replies: list[str]) -> TestClient:
        monkeypatch.setenv("EVAL_HOOKS_ENABLED", "true")
        monkeypatch.setenv("APP_SECRET", "test-secret")
        monkeypatch.setattr(main, "_llm", make_llm(replies, clock))
        monkeypatch.setattr(main, "_clients", {"test-key": tms})
        monkeypatch.setattr(main, "_store", Store(":memory:"))
        monkeypatch.setattr(main, "_sessions", {})
        monkeypatch.setattr(main, "ist_today", lambda: TODAY)
        return TestClient(main.app)

    wire.tms = tms
    return wire


def test_the_hooks_are_off_unless_the_flag_is_set(monkeypatch):
    monkeypatch.delenv("EVAL_HOOKS_ENABLED", raising=False)
    response = TestClient(main.app).post(
        "/api/eval/conversations", json={"awb": "AWB1", "tms_api_key": "k"}
    )
    assert response.status_code == 404


def test_starting_a_conversation_returns_the_opening_message(wired):
    # FR-3.1 the opening is templated, so it needs no model call at all
    client = wired([])

    response = client.post(
        "/api/eval/conversations", json={"awb": "AWB1", "tms_api_key": "test-key"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["conversation_id"]
    assert body["messages"][0]["text"].startswith("Hi - we tried to deliver")
    assert body["messages"][0]["text"].endswith("?")


def test_a_confirmed_reattempt_is_written_before_the_response_returns(wired):
    # section 7: the write-back is awaited, so a caller reading the TMS next sees it
    client = wired(
        [
            json.dumps(
                {
                    "intent": "reattempt",
                    "day_offset": 2,
                    "slot": "morning",
                    "reply": "Parso subah theek hai?",
                }
            ),
            json.dumps({"intent": "affirm", "reply": "Done - that is confirmed."}),
        ]
    )
    started = client.post(
        "/api/eval/conversations", json={"awb": "AWB1", "tms_api_key": "test-key"}
    )
    conversation_id = started.json()["conversation_id"]

    first = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": "Main ghar pe nahi tha, parso subah theek hai"},
    )
    assert first.status_code == 200
    assert wired.tms.fake.shipment["next_attempt"] is None, "nothing written before a yes"

    second = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": "Haan sahi hai"},
    )

    assert second.status_code == 200
    assert wired.tms.fake.shipment["next_attempt"] == {"date": "2026-12-30", "slot": "morning"}


def test_a_pending_proposal_survives_a_restart(wired):
    # NFR-7 a free-tier host restarts between calls; the proposal and the
    # caller's TMS key are reloaded from the store
    client = wired(
        [
            json.dumps(
                {
                    "intent": "reattempt",
                    "day_offset": 2,
                    "slot": "morning",
                    "reply": "Parso subah theek hai?",
                }
            ),
            json.dumps({"intent": "affirm", "reply": "Done - that is confirmed."}),
        ]
    )
    started = client.post(
        "/api/eval/conversations", json={"awb": "AWB1", "tms_api_key": "test-key"}
    )
    conversation_id = started.json()["conversation_id"]

    client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": "Main ghar pe nahi tha, parso subah theek hai"},
    )

    main._sessions.clear()  # the process restarted here

    second = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": "Haan sahi hai"},
    )

    assert second.status_code == 200
    assert wired.tms.fake.shipment["next_attempt"] == {"date": "2026-12-30", "slot": "morning"}


def test_an_unknown_awb_is_a_json_404(wired):
    client = wired([])
    response = client.post(
        "/api/eval/conversations", json={"awb": "NOPE", "tms_api_key": "test-key"}
    )
    assert response.status_code == 404


def test_an_unknown_conversation_is_a_json_404(wired):
    client = wired([])
    response = client.post("/api/eval/conversations/deadbeef/messages", json={"text": "hello"})
    assert response.status_code == 404


def test_the_tms_key_is_stored_encrypted(wired):
    client = wired([])
    started = client.post(
        "/api/eval/conversations", json={"awb": "AWB1", "tms_api_key": "test-key"}
    )
    row = main.store().conversation(started.json()["conversation_id"])

    assert row["api_key"], "the key is persisted so a restart can resume"
    assert "test-key" not in row["api_key"]


def test_a_turn_records_its_token_usage(wired):
    # FR-5.6 the rupee figure has to come from recorded usage, not from a claim
    client = wired(
        [
            json.dumps(
                {
                    "intent": "reattempt",
                    "day_offset": 2,
                    "slot": "morning",
                    "reply": "Parso subah theek hai?",
                }
            )
        ]
    )
    started = client.post(
        "/api/eval/conversations", json={"awb": "AWB1", "tms_api_key": "test-key"}
    )
    conversation_id = started.json()["conversation_id"]

    client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": "Main ghar pe nahi tha, parso subah theek hai"},
    )

    usage = main.store().usage(conversation_id)
    assert usage is not None
    assert usage["prompt_tokens"] > 0
    assert usage["cost_inr"] > 0


@pytest.mark.parametrize("text", ["", "   ", "\n\t "])
def test_a_blank_message_is_rejected_before_any_model_call(wired, text):  # noqa: F811
    # phase 4 report: blank text got a 200 and a customer-facing reply
    client = wired(['{"intent": "unknown", "reply": "should never be written"}'])
    created = client.post(
        "/api/eval/conversations", json={"awb": "AWB1", "tms_api_key": "test-key"}
    )
    cid = created.json()["conversation_id"]

    response = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": text})

    assert response.status_code == 422
    assert "empty" in response.json()["detail"].lower()
    messages = main.store().messages(cid)
    assert [m["role"] for m in messages] == ["agent"], "only the opening message is stored"
