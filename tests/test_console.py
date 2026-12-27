from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main
from app.agent import Conversation
from app.store import Store


@pytest.fixture
def client(monkeypatch):
    store = Store(":memory:")
    monkeypatch.setattr(main, "_store", store)
    monkeypatch.setattr(main, "_sessions", {})
    monkeypatch.setattr(main, "_clients", {})
    store.open_conversation("c1", "AWB1", language="hinglish", reason_code="CUSTOMER_NOT_REACHABLE")
    store.open_conversation("c3", "AWB3", language="tanglish", reason_code="CUSTOMER_NOT_REACHABLE")
    store.open_conversation("c2", "AWB2", language="ta", reason_code="ADDRESS_ISSUE")
    store.update_conversation("c2", status="resolved", outcome="address_update")
    store.add_message("c1", "agent", "Namaste - aaj delivery nahi ho payi.")
    store.add_timeline("AWB1", "CONVERSATION_OPENED", "c1")
    return TestClient(main.app)


def test_the_list_shows_every_conversation(client):
    body = client.get("/api/conversations").json()
    assert {c["id"] for c in body["conversations"]} == {"c1", "c2", "c3"}


def test_filters_narrow_the_list(client):
    # FR-5.2
    assert [
        c["id"] for c in client.get("/api/conversations?status=resolved").json()["conversations"]
    ] == ["c2"]
    assert [
        c["id"] for c in client.get("/api/conversations?language=hinglish").json()["conversations"]
    ] == ["c1"]
    assert [
        c["id"] for c in client.get("/api/conversations?language=tanglish").json()["conversations"]
    ] == ["c3"]
    assert [
        c["id"]
        for c in client.get("/api/conversations?reason_code=ADDRESS_ISSUE").json()["conversations"]
    ] == ["c2"]
    assert [
        c["id"]
        for c in client.get("/api/conversations?outcome=address_update").json()["conversations"]
    ] == ["c2"]


def test_the_awb_search_matches_a_substring(client):
    assert [c["id"] for c in client.get("/api/conversations?q=AWB2").json()["conversations"]] == [
        "c2"
    ]


def test_the_conversation_detail_carries_transcript_and_timeline(client):
    # FR-5.3
    body = client.get("/api/conversations/c1").json()
    assert body["conversation"]["awb"] == "AWB1"
    assert body["messages"][0]["role"] == "agent"
    assert body["timeline"][0]["event"] == "CONVERSATION_OPENED"


def test_an_unknown_conversation_is_a_404(client):
    assert client.get("/api/conversations/nope").status_code == 404


def test_takeover_pauses_the_agent(client):
    # FR-5.4
    body = client.post("/api/conversations/c1/takeover").json()
    assert body["conversation"]["human_takeover"] == 1
    timeline = client.get("/api/conversations/c1").json()["timeline"]
    assert [e["event"] for e in timeline][-1] == "HUMAN_TAKEOVER"


def test_a_taken_over_conversation_gets_no_agent_reply(client, monkeypatch):
    monkeypatch.setenv("EVAL_HOOKS_ENABLED", "true")
    client.post("/api/conversations/c1/takeover")
    monkeypatch.setattr(
        main,
        "_sessions",
        {"c1": main.Session(Conversation(id="c1", awb="AWB1"), "key", {})},
    )

    response = client.post("/api/eval/conversations/c1/messages", json={"text": "hello?"})

    assert response.status_code == 200
    assert response.json()["messages"] == []


def test_an_ops_reply_is_recorded_as_ops(client):
    body = client.post(
        "/api/conversations/c1/reply", json={"text": "Main Fatima, aapki madad karti hoon."}
    ).json()
    assert body["messages"][-1]["role"] == "ops"
    assert client.get("/api/conversations/c1").json()["conversation"]["human_takeover"] == 1


def test_the_console_pages_are_served(client):
    assert client.get("/").status_code == 200
    assert client.get("/chat").status_code == 200


def test_the_console_never_returns_the_tms_key(client, monkeypatch):
    # the console has no auth, and the session row now carries the caller's key
    store = main.store()
    store.open_conversation("c3", "AWB3")
    store.save_session(
        "c3",
        api_key="tms_secret_key",
        context={"reason_code": "ADDRESS_ISSUE"},
        proposal={"outcome": "prepaid", "payload": {}, "token": "tok", "expires_at": 1.0},
        status="open",
        language="en",
        outcome=None,
        needs_human=False,
        opted_out=False,
        reminder_sent=False,
    )

    listed = client.get("/api/conversations").text
    detail = client.get("/api/conversations/c3").text

    for body in (listed, detail):
        assert "tms_secret_key" not in body
        assert "expires_at" not in body


def test_the_language_filter_offers_every_language_we_serve():
    # the phase 2 language retest: tanglish conversations were stored but the
    # console could not filter to them. The options now live in the React page.
    from pathlib import Path

    from app.agent import LANGUAGES

    source = (
        Path(__file__).resolve().parent.parent / "frontend" / "src" / "pages" / "ConsolePage.tsx"
    ).read_text()
    for language in LANGUAGES:
        assert f"'{language}'" in source, f"{language} is missing from the console filter"


def test_the_brand_filter_narrows_the_list(client):
    # FR-5.2 the phase 5 report found no brand control and no brand filtering
    store = main.store()
    store.open_conversation(
        "c9", "AWB9", language="en", brand="boAt", reason_code="CUSTOMER_NOT_REACHABLE"
    )
    store.open_conversation(
        "c10", "AWB10", language="en", brand="Plum", reason_code="CUSTOMER_NOT_REACHABLE"
    )

    rows = client.get("/api/conversations?brand=Plum").json()["conversations"]
    assert [row["id"] for row in rows] == ["c10"]
    assert rows[0]["brand"] == "Plum"


def test_the_brand_list_offers_the_configured_brands(client):
    from app.brands import BRANDS

    brands = client.get("/api/brands").json()["brands"]
    assert set(BRANDS) <= set(brands)


def test_a_repeat_takeover_is_idempotent_and_logs_one_event(client):
    first = client.post("/api/conversations/c1/takeover")
    second = client.post("/api/conversations/c1/takeover")

    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["conversation"]["human_takeover"] == 1
    assert second.json()["conversation"]["human_takeover"] == 1

    events = [e["event"] for e in main.store().timeline("AWB1")]
    assert events.count("HUMAN_TAKEOVER") == 1, "the second click is a no-op"


def test_a_takeover_on_an_unknown_conversation_is_a_404(client):
    assert client.post("/api/conversations/nope/takeover").status_code == 404


def test_a_conversation_opened_before_the_brand_column_still_gets_one():
    # the migration adds the column to an old database and backfills it from
    # the session context
    store = Store(":memory:")
    store.open_conversation("legacy", "AWB1", language="en", reason_code="ADDRESS_ISSUE")
    store._db.execute(
        "UPDATE conversation SET context = ? WHERE id = 'legacy'", ('{"brand": "Wakefit"}',)
    )
    store._db.execute("ALTER TABLE conversation DROP COLUMN brand")
    store._db.commit()

    store._migrate()

    assert store.conversation("legacy")["brand"] == "Wakefit"


def test_the_console_offers_release_for_a_manual_takeover():
    # the button used to render only for outage/handoff threads, so an operator
    # who took a thread over by hand had no way to hand it back
    source = (
        Path(__file__).resolve().parent.parent / "frontend" / "src" / "pages" / "ConsolePage.tsx"
    ).read_text()
    squeezed = " ".join(source.split())
    assert "conversation.human_takeover === 1" in squeezed
    assert "Return to agent" in squeezed


def test_the_brand_list_never_shows_initials(client):
    # the brand filter offered "P" and "W" because the store returns names and the
    # endpoint indexed row[0] into each of them
    store = main.store()
    store.open_conversation(
        "c11", "AWB11", language="en", brand="Plum", reason_code="ADDRESS_ISSUE"
    )

    brands = client.get("/api/brands").json()["brands"]

    assert "Plum" in brands
    assert "P" not in brands
    assert all(len(brand) > 1 for brand in brands), f"single-letter brand in {brands}"
