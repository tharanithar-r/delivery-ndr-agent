"""FastAPI app.

Section 7 the eval test hooks - the gate the automated tests call
FR-4.5   a write that exhausts its retries is surfaced, never reported as success
NFR-10   a failed model call degrades to a holding message, it does not 500
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .agent import Conversation, Proposal, hand_back, hand_off, reminder
from .brands import BRANDS
from .ingest import poll_forever, to_row
from .llm import LlmClient, LlmError
from .orchestrator import opening_message, respond
from .rules import ist_today
from .safety import MaskingFilter, is_stop, to_llm_context
from .store import Store
from .tms import TmsClient, TmsError, WriteResult
from .vault import Vault

load_dotenv()

# FR-2.7 the poller and FR-3.8 the one reminder. Both were written and neither
# was ever started; these are the knobs that run them.
POLL_INTERVAL_SECONDS = float(os.environ.get("POLL_INTERVAL_SECONDS", 60))
REMINDER_INTERVAL_SECONDS = float(os.environ.get("REMINDER_INTERVAL_SECONDS", 60))
REMINDER_IDLE_SECONDS = float(os.environ.get("REMINDER_IDLE_SECONDS", 3600))


def install_masking() -> None:
    """FR-6.2 put the masking filter on every logger that can print a record."""
    filt = MaskingFilter()
    for name in ("", "app", "uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.addFilter(filt)
        for handler in logger.handlers:
            handler.addFilter(filt)


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Start the background work with the server, and stop it cleanly."""
    install_masking()
    tasks = _start_background_work()
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(title="Dellivery NDR rescue", lifespan=lifespan)

HOLDING_MESSAGE = "Thanks - our delivery team will call you shortly to sort this out."

_store: Store | None = None
_llm: LlmClient | None = None
_sessions: dict[str, Session] = {}
_clients: dict[str, TmsClient] = {}
MAX_CLIENTS = 32
_locks: dict[str, asyncio.Lock] = {}
_last_turn: dict[str, tuple[str, float, dict]] = {}

# A repeated POST inside this window is a retry, not a customer repeating
# themselves. A person typing the same line again takes longer than this.
DUPLICATE_WINDOW_SECONDS = 5.0


def _lock_for(conversation_id: str) -> asyncio.Lock:
    """One lock per conversation, so turns queue instead of interleaving."""
    if conversation_id not in _locks:
        _locks[conversation_id] = asyncio.Lock()
    return _locks[conversation_id]


def _opted_out(row: dict) -> bool:
    """FR-6.5 an opted-out customer stays opted out - on every path.

    The flag can be set before the TMS write lands, so both the flag and the
    status count as stopped.
    """
    return bool(row.get("opted_out")) or row.get("status") == "opted_out"


def _replayed(conversation_id: str, text: str) -> dict | None:
    """The reply to a message we already answered in the last few seconds."""
    last = _last_turn.get(conversation_id)
    if last is None:
        return None
    last_text, at, response = last
    if last_text == text and time.time() - at < DUPLICATE_WINDOW_SECONDS:
        return response
    return None


@dataclass
class Session:
    conversation: Conversation
    api_key: str
    context: dict


def store() -> Store:
    global _store
    if _store is None:
        _store = Store(os.environ.get("SQLITE_PATH", ".state/app.db"))
    return _store


def llm() -> LlmClient:
    global _llm
    if _llm is None:
        _llm = LlmClient.from_env()
    return _llm


def _vault() -> Vault:
    """Built per call: hashing one short secret is cheaper than cached state."""
    return Vault.from_env()


def tenant_of(api_key: str) -> str:
    """FR-6.2 a stable id for a TMS key - the hash, never the key itself."""
    return hashlib.sha256(api_key.encode()).hexdigest()[:16]


def client_for(api_key: str) -> TmsClient:
    """One client per TMS key, so the rate limit bucket is shared.

    The cache is bounded: an unbounded one would hold a client (and a socket)
    for every key that ever called, which a long-running deployment cannot do.
    Evicted clients are closed in the background; the rate limiter lives on the
    shared limiter, so the bucket carries over.
    """
    client = _clients.pop(api_key, None)
    if client is not None:
        _clients[api_key] = client
        return client

    client = TmsClient(api_key)
    _clients[api_key] = client
    while len(_clients) > MAX_CLIENTS:
        oldest_key = next(iter(_clients))
        _close_later(_clients.pop(oldest_key))
    return client


def _close_later(client: TmsClient) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(client.aclose())


def _session(conversation_id: str) -> Session | None:
    """From memory, or rebuilt from the store after a restart.

    NFR-7: a free-tier host can restart between two eval hook calls, and the
    pending proposal plus the caller's TMS key have to survive that.
    """
    if session := _sessions.get(conversation_id):
        return session

    row = store().conversation(conversation_id)
    api_key = _vault().decrypt(row.get("api_key") if row else None)
    if not row or not api_key:
        return None

    conversation = Conversation(
        id=row["id"],
        awb=row["awb"],
        language=row["language"] or "en",
        status=row["status"],
        needs_human=bool(row["needs_human"]),
        handoff_reason=row.get("handoff_reason") or "",
        opted_out=bool(row["opted_out"]),
        reminder_sent=bool(row["reminder_sent"]),
        outcome=row["outcome"],
        draft=json.loads(row.get("draft") or "{}"),
    )
    if row.get("proposal"):
        saved = json.loads(row["proposal"])
        conversation.proposal = Proposal(
            outcome=saved["outcome"],
            payload=saved["payload"],
            token=saved["token"],
            expires_at=saved["expires_at"],
        )

    session = Session(
        conversation=conversation,
        api_key=api_key,
        context=json.loads(row.get("context") or "{}"),
    )
    _sessions[conversation_id] = session
    return session


def _persist(session: Session) -> None:
    conversation = session.conversation
    proposal = None
    if conversation.proposal:
        proposal = {
            "outcome": conversation.proposal.outcome,
            "payload": conversation.proposal.payload,
            "token": conversation.proposal.token,
            "expires_at": conversation.proposal.expires_at,
        }
    store().save_session(
        conversation.id,
        api_key=_vault().encrypt(session.api_key),
        context=session.context,
        proposal=proposal,
        status=conversation.status,
        language=conversation.language,
        outcome=conversation.outcome,
        needs_human=conversation.needs_human,
        opted_out=conversation.opted_out,
        reminder_sent=conversation.reminder_sent,
        draft=conversation.draft or None,
        handoff_reason=conversation.handoff_reason or None,
    )


def _record_usage(conversation_id: str, used: list) -> None:
    """FR-5.6 attribute the tokens this turn spent to its conversation.

    The completions report their own usage, so a second turn running at the
    same time cannot leak its tokens into this one's bill.
    """
    if not used:
        return
    store().add_usage(
        conversation_id,
        llm().model,
        sum(result.prompt_tokens for result in used),
        sum(result.completion_tokens for result in used),
        sum(result.cost_inr for result in used),
    )


def eval_hooks_enabled() -> bool:
    return os.environ.get("EVAL_HOOKS_ENABLED", "").strip().lower() in {"1", "true", "yes"}


# --- background work --------------------------------------------------------


def _start_background_work() -> list[asyncio.Task]:
    """FR-2.7 poll the NDR feed, FR-3.8 send the one reminder.

    The poller needs a TMS key, so it only starts when one is configured -
    the eval hooks carry their own key per request and never need this.
    """
    tasks: list[asyncio.Task] = []
    key = os.environ.get("TMS_POLL_KEY") or os.environ.get("TMS_API_KEY")
    if key:
        tasks.append(
            asyncio.create_task(
                poll_forever(client_for(key), store(), interval=POLL_INTERVAL_SECONDS)
            )
        )
    tasks.append(asyncio.create_task(reminder_forever()))
    return tasks


async def reminder_forever() -> None:
    """FR-3.8 a quiet conversation gets one reminder, and no more."""
    while True:
        try:
            send_due_reminders()
        except Exception:
            # a failed pass is logged, never fatal - the next pass retries it
            print("reminder pass failed", flush=True)
        await asyncio.sleep(REMINDER_INTERVAL_SECONDS)


def send_due_reminders(now: float | None = None) -> int:
    """Send the reminder for every conversation that has gone quiet.

    Returns how many were sent. A conversation that already had its reminder,
    opted out, or was taken over by the desk is skipped.
    """
    moment = time.time() if now is None else now
    sent = 0
    for row in store().conversations(status="open"):
        if row.get("reminder_sent") or row.get("opted_out") or row.get("human_takeover"):
            continue
        history = store().messages(row["id"])
        if not history:
            continue
        last_at = datetime.fromisoformat(history[-1]["at"]).timestamp()
        if moment - last_at < REMINDER_IDLE_SECONDS:
            continue
        session = _session(row["id"])
        if session is None:
            continue
        text = reminder(session.conversation)
        if text is None:
            continue
        store().add_message(row["id"], "agent", text, language=session.conversation.language)
        store().add_timeline(row["awb"], "REMINDER_SENT", row["id"], row.get("tenant") or "")
        store().update_conversation(
            row["id"], reminder_sent=1, reminder_sent_at=datetime.now().astimezone().isoformat()
        )
        _persist(session)
        sent += 1
    return sent


def _require_eval() -> None:
    if not eval_hooks_enabled():
        raise HTTPException(status_code=404, detail="eval hooks are disabled")


class NewConversation(BaseModel):
    awb: str
    tms_api_key: str


class NewMessage(BaseModel):
    text: str


async def apply_write(client: TmsClient, awb: str, outcome: str, payload: dict) -> WriteResult:
    """FR-4.2 the right endpoint for the outcome."""
    if outcome == "reattempt":
        return await client.reattempt(
            awb, payload["date"], payload["slot"], note="confirmed on chat"
        )
    if outcome == "address_update":
        return await client.update_address(
            awb,
            payload["line1"],
            payload["landmark"],
            payload.get("city", ""),
            payload["pincode"],
        )
    if outcome == "prepaid":
        return await client.switch_to_prepaid(awb)
    if outcome == "rto":
        return await client.confirm_rto(awb, payload.get("reason", "customer refused"))
    if outcome == "opt_out":
        return await client.opt_out(awb)
    raise ValueError(f"unknown outcome {outcome}")


@app.post("/api/eval/conversations")
async def create_conversation(body: NewConversation) -> dict:
    """Section 7: start the conversation for that shipment's NDR.

    The NDR is read from the TMS with the caller's key, never from a cache.
    """
    _require_eval()
    client = client_for(body.tms_api_key)

    try:
        ndr = await client.get_ndr(body.awb)
    except TmsError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if ndr is None:
        raise HTTPException(status_code=404, detail=f"no NDR for {body.awb}")

    context = to_llm_context(ndr)
    conversation = Conversation(
        id=secrets.token_hex(8),
        awb=ndr["awb"],
        language=context.get("language") or "en",
    )
    session = Session(conversation, body.tms_api_key, context)
    _sessions[conversation.id] = session

    store().record_ndr(to_row(ndr))
    tenant = tenant_of(body.tms_api_key)
    store().add_timeline(conversation.awb, "CONVERSATION_OPENED", conversation.id, tenant)
    store().open_conversation(
        conversation.id,
        conversation.awb,
        language=conversation.language,
        reason_code=context.get("reason_code"),
        brand=context.get("brand"),
        tenant=tenant,
    )
    _persist(session)

    text = opening_message(conversation, context)
    store().add_message(conversation.id, "agent", text, language=conversation.language)

    return {"conversation_id": conversation.id, "messages": [{"text": text}]}


@app.post("/api/eval/conversations/{conversation_id}/messages")
async def send_message(conversation_id: str, body: NewMessage) -> dict:
    """Section 7: one customer message, answered once the write-back is done.

    The TMS write is awaited before this returns, so a caller that reads the
    shipment immediately after sees it.
    """
    # One turn at a time per conversation, and a retried POST is not a second
    # turn: without both, two concurrent messages can interleave against the
    # same pending proposal.
    async with _lock_for(conversation_id):
        replay = _replayed(conversation_id, body.text)
        if replay is not None:
            return replay
        response = await _handle_turn(conversation_id, body)
        session = _sessions.get(conversation_id)
        opted_out = bool(session and session.conversation.opted_out)
        if response["messages"] and not opted_out:
            _last_turn[conversation_id] = (body.text, time.time(), response)
        else:
            # Nothing was said, or the customer just opted out: a repeat of this
            # message must not replay a confirmation to someone who asked us to
            # stop. It gets another attempt instead (a failed opt-out, say).
            _last_turn.pop(conversation_id, None)
        return response


async def _record_opt_out(client: TmsClient, conversation: Conversation, session: Session) -> bool:
    """FR-6.4 write the opt-out through, whoever is holding the thread.

    One owner for both outcomes: a landed opt-out ends any handoff, a failed
    one leaves the thread in the human queue with the write still owed.
    """
    conversation.opted_out = True
    tenant = tenant_of(client.api_key)
    try:
        result = await apply_write(client, conversation.awb, "opt_out", {})
    except (TmsError, ValueError) as exc:
        hand_off(conversation, "writeback")
        store().add_timeline(conversation.awb, "WRITEBACK_FAILED", str(exc), tenant)
        _persist(session)
        return False

    conversation.outcome = "opt_out"
    hand_back(conversation, "opted_out")
    store().add_timeline(
        conversation.awb,
        f"WRITEBACK_{result.status.upper()}",
        f"opt_out {result.idempotency_key[:12]}",
        tenant,
    )
    _persist(session)
    return True


async def _handle_turn(conversation_id: str, body: NewMessage) -> dict:
    _require_eval()
    if not body.text.strip():
        # nothing to answer: say so instead of spending a model call on a blank
        # message and inventing a customer-facing reply
        raise HTTPException(status_code=422, detail="text must not be empty")
    session = _session(conversation_id)
    if session is None:
        raise HTTPException(status_code=404, detail="unknown conversation")

    conversation = session.conversation
    client = client_for(session.api_key)
    tenant = tenant_of(session.api_key)

    store().add_message(conversation_id, "customer", body.text, language=conversation.language)
    stored = store().conversation(conversation_id)
    # FR-5.4 the desk owns a thread once an operator takes it, and also when it
    # was handed over for a reason the agent cannot fix by itself - abuse, a
    # conflicting booking, a failed write. Only a model outage hands itself
    # back. A thread with the desk gets no automated proposal and no write.
    # FR-6.4 an opt-out is written once. A second STOP phrase on a thread that
    # is already opted out writes nothing - unless the first write never
    # landed, in which case this is the retry that gets it through.
    if conversation.opted_out and is_stop(body.text):
        if conversation.outcome != "opt_out":
            await _record_opt_out(client, conversation, session)
        return {"messages": []}

    with_desk = bool(stored and stored["human_takeover"]) or (
        conversation.needs_human and conversation.handoff_reason not in {"", "outage"}
    )
    if with_desk:
        if is_stop(body.text):
            # FR-6.4 a STOP is legal, not a routing question: it is honoured
            # even while the desk owns the thread
            await _record_opt_out(client, conversation, session)
        return {"messages": []}

    async def lookup(pincode: str):
        return await client.get_pincode(pincode)

    used: list = []

    try:
        turn = await respond(
            conversation,
            body.text,
            llm=llm(),
            context=session.context,
            today=ist_today(),
            now=time.time(),
            pincode_lookup=lookup,
            usage=used,
        )
    except LlmError:
        # NFR-10 degrade, don't crash the turn. The thread is handed to the
        # desk - status and flag together, so the console filter finds it and
        # the reminder loop (which only looks at open threads) leaves it alone.
        hand_off(conversation, "outage")
        store().add_timeline(conversation.awb, "LLM_UNAVAILABLE", conversation.id, tenant)
        store().add_message(
            conversation_id, "agent", HOLDING_MESSAGE, language=conversation.language
        )
        _persist(session)
        _record_usage(conversation_id, used)
        return {"messages": [{"text": HOLDING_MESSAGE}]}

    _record_usage(conversation_id, used)
    if turn.refusal is not None:
        # FR-10.4 the stable code the router returned, in the timeline the
        # console reads - the console has no other way to show it
        store().add_timeline(conversation.awb, "REFUSED", str(turn.refusal), tenant)
    replies = list(turn.replies)

    if turn.write is not None:
        outcome, payload = turn.write
        if outcome == "opt_out":
            # FR-6.4 one owner for the opt-out write, on every path; nothing is
            # said to the customer when it fails
            if not await _record_opt_out(client, conversation, session):
                replies = []
        else:
            try:
                result = await apply_write(client, conversation.awb, outcome, payload)
            except (TmsError, ValueError) as exc:
                # FR-4.5 never report a failed write as success
                hand_off(conversation, "writeback")
                store().add_timeline(conversation.awb, "WRITEBACK_FAILED", str(exc), tenant)
                replies = [HOLDING_MESSAGE]
            else:
                conversation.outcome = outcome
                store().add_timeline(
                    conversation.awb,
                    f"WRITEBACK_{result.status.upper()}",
                    f"{outcome} {result.idempotency_key[:12]}",
                    tenant,
                )
                if result.status == "conflict":
                    # another conversation already booked this shipment: nothing
                    # was written here, so this conversation is not resolved
                    hand_off(conversation, "conflict")
                    conversation.outcome = None
                    store().add_timeline(
                        conversation.awb, "REATTEMPT_CONFLICT", result.idempotency_key[:12], tenant
                    )
                    replies = [HOLDING_MESSAGE]

    # An answered turn ends an outage handoff: the agent is working again, so
    # the thread goes back to open (or resolved, if this turn resolved it). A
    # handoff for any other reason - abuse, a conflicting booking, a failed
    # write - stays until a person has looked at it.
    answered = bool(replies) and replies[0] != HOLDING_MESSAGE
    if answered and conversation.handoff_reason == "outage":
        hand_back(conversation, "resolved" if turn.status == "resolved" else "open")

    # a resolved thread needs nobody: status and flag must never disagree
    if conversation.status == "resolved":
        hand_back(conversation, "resolved")

    for reply in replies:
        store().add_message(conversation_id, "agent", reply, language=conversation.language)
    _persist(session)
    if conversation.status == "resolved":
        store().mark_resolved(conversation_id)

    return {"messages": [{"text": reply} for reply in replies]}


# --- ops console (M5) -------------------------------------------------------

STATIC = Path(__file__).parent / "static"
# The React bundle built from frontend/ by `npm run build`.
WEB = STATIC / "app"
WEB.mkdir(parents=True, exist_ok=True)
app.mount("/app", StaticFiles(directory=WEB), name="web")

# Never expose the caller's TMS key, the model context or the proposal state
# over HTTP - the console has no auth, and a key is not UI data.
PRIVATE_FIELDS = {"api_key", "context", "proposal"}


def _public(row: dict | None) -> dict:
    return {key: value for key, value in (row or {}).items() if key not in PRIVATE_FIELDS}


@app.get("/api/conversations")
def list_conversations(
    status: str | None = None,
    reason_code: str | None = None,
    outcome: str | None = None,
    language: str | None = None,
    brand: str | None = None,
    q: str | None = None,
) -> dict:
    """FR-5.1 live list, FR-5.2 filters."""
    return {
        "conversations": [
            _public(row)
            for row in store().conversations(
                status=status or None,
                reason_code=reason_code or None,
                outcome=outcome or None,
                language=language or None,
                brand=brand or None,
                q=q or None,
            )
        ]
    }


@app.get("/api/brands")
def list_brands() -> dict:
    """FR-5.2 the brand filter's options: the configured brands plus any seen."""
    seen = {row[0] for row in store().brands()}
    return {"brands": sorted(seen | set(BRANDS))}


@app.get("/api/conversations/{conversation_id}")
def get_conversation(conversation_id: str) -> dict:
    """FR-5.3 transcript, outcome and the per-shipment timeline."""
    row = store().conversation(conversation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="unknown conversation")
    return {
        "conversation": _public(row),
        "messages": store().messages(conversation_id),
        "timeline": store().timeline(row["awb"], row.get("tenant") or ""),
    }


@app.post("/api/conversations/{conversation_id}/takeover")
def take_over(conversation_id: str) -> dict:
    """FR-5.4 an operator takes the thread; the agent stops sending."""
    row = store().conversation(conversation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="unknown conversation")
    if _opted_out(row):
        raise HTTPException(status_code=409, detail="this customer opted out")
    if store().take_over(conversation_id):
        # only the call that actually took the thread logs the event, so two
        # operators clicking at once leave one takeover and one timeline entry
        store().add_timeline(row["awb"], "HUMAN_TAKEOVER", conversation_id, row.get("tenant") or "")
    return {"conversation": _public(store().conversation(conversation_id))}


@app.post("/api/conversations/{conversation_id}/release")
def release(conversation_id: str) -> dict:
    """FR-5.4 hand a thread back to the agent once the desk has looked at it."""
    row = store().conversation(conversation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="unknown conversation")
    if _opted_out(row):
        raise HTTPException(status_code=409, detail="an opted-out customer stays opted out")

    # handing a finished thread back to the agent leaves it finished: the
    # outcome, the resolution stamp and the FR-5.5 numbers all still stand
    finished = row["status"] == "resolved"
    store().update_conversation(
        conversation_id,
        human_takeover=0,
        needs_human=0,
        handoff_reason=None,
        status="resolved" if finished else "open",
    )
    store().add_timeline(row["awb"], "RELEASED_TO_AGENT", conversation_id, row.get("tenant") or "")
    # drop the cached session so the next turn sees the released state
    _sessions.pop(conversation_id, None)
    return {"conversation": _public(store().conversation(conversation_id))}


@app.post("/api/conversations/{conversation_id}/reply")
def ops_reply(conversation_id: str, body: NewMessage) -> dict:
    """An operator replies by hand. Taking over is implied."""
    if not body.text.strip():
        # nothing to send: say so before the takeover and the transcript move
        raise HTTPException(status_code=422, detail="text must not be empty")
    row = store().conversation(conversation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="unknown conversation")
    if _opted_out(row):
        # FR-6.4 nothing is said to a customer who opted out, by the agent or
        # by hand - and nothing about the thread changes either
        raise HTTPException(status_code=409, detail="this customer opted out")
    # A reply on a thread that already reached its outcome is a late note: the
    # desk owns it from here (FR-5.4), but the outcome, the resolution stamp
    # and FR-5.5's numbers stay as they are - a human talking again does not
    # un-rescue a parcel that was already booked.
    finished = row["status"] == "resolved"
    store().update_conversation(
        conversation_id,
        human_takeover=1,
        needs_human=0 if finished else 1,
        status="resolved" if finished else "needs_human",
    )
    store().add_message(conversation_id, "ops", body.text, language=row.get("language"))
    store().add_timeline(row["awb"], "OPS_REPLY", conversation_id, row.get("tenant") or "")
    return {"messages": store().messages(conversation_id)}


@app.get("/api/metrics")
def get_metrics() -> dict:
    """FR-5.5 contacted, resolved, rescued %, time to resolve, Rs per rescue."""
    return store().metrics()


@app.get("/guardrails")
def guardrails_page() -> FileResponse:
    """FR-5.7 the judge-facing page: every protection and where it is enforced."""
    return FileResponse(WEB / "index.html")


@app.get("/")
def console_page() -> FileResponse:
    """The single-page console. /chat is the same bundle, routed on the path."""
    return FileResponse(WEB / "index.html")


@app.get("/chat")
def chat_page() -> FileResponse:
    return FileResponse(WEB / "index.html")
