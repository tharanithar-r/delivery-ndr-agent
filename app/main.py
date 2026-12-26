"""FastAPI app.

Section 7 the eval test hooks - the gate the automated tests call
FR-4.5   a write that exhausts its retries is surfaced, never reported as success
NFR-10   a failed model call degrades to a holding message, it does not 500
"""

from __future__ import annotations

import json
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .agent import Conversation, Proposal
from .ingest import to_row
from .llm import LlmClient, LlmError
from .orchestrator import opening_message, respond
from .rules import ist_today
from .safety import to_llm_context
from .store import Store
from .tms import TmsClient, TmsError, WriteResult
from .vault import Vault

app = FastAPI(title="Dellivery NDR rescue")

HOLDING_MESSAGE = "Thanks - our delivery team will call you shortly to sort this out."

_store: Store | None = None
_llm: LlmClient | None = None
_sessions: dict[str, Session] = {}
_clients: dict[str, TmsClient] = {}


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


def client_for(api_key: str) -> TmsClient:
    """One client per TMS key, so the rate limit bucket is shared."""
    if api_key not in _clients:
        _clients[api_key] = TmsClient(api_key)
    return _clients[api_key]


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
    )


def _record_usage(conversation_id: str, before: tuple[float, float, float]) -> None:
    """FR-5.6 attribute the tokens this turn spent to its conversation."""
    totals = llm().totals
    store().add_usage(
        conversation_id,
        llm().model,
        int(totals["prompt_tokens"] - before[0]),
        int(totals["completion_tokens"] - before[1]),
        totals["cost_inr"] - before[2],
    )


def eval_hooks_enabled() -> bool:
    return os.environ.get("EVAL_HOOKS_ENABLED", "").strip().lower() in {"1", "true", "yes"}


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
    store().add_timeline(conversation.awb, "CONVERSATION_OPENED", conversation.id)
    store().open_conversation(
        conversation.id,
        conversation.awb,
        language=conversation.language,
        reason_code=context.get("reason_code"),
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
    _require_eval()
    session = _session(conversation_id)
    if session is None:
        raise HTTPException(status_code=404, detail="unknown conversation")

    conversation = session.conversation
    client = client_for(session.api_key)

    store().add_message(conversation_id, "customer", body.text, language=conversation.language)
    stored = store().conversation(conversation_id)
    if stored and stored["human_takeover"]:
        # FR-5.4 once an operator takes over, the agent stays out of it
        return {"messages": []}

    async def lookup(pincode: str):
        return await client.get_pincode(pincode)

    totals = llm().totals
    before = (totals["prompt_tokens"], totals["completion_tokens"], totals["cost_inr"])

    try:
        turn = await respond(
            conversation,
            body.text,
            llm=llm(),
            context=session.context,
            today=ist_today(),
            now=time.time(),
            pincode_lookup=lookup,
        )
    except LlmError:
        # NFR-10 degrade, don't crash the turn
        conversation.needs_human = True
        store().add_timeline(conversation.awb, "LLM_UNAVAILABLE", conversation.id)
        _persist(session)
        _record_usage(conversation_id, before)
        return {"messages": [{"text": HOLDING_MESSAGE}]}

    _record_usage(conversation_id, before)
    replies = list(turn.replies)

    if turn.write is not None:
        outcome, payload = turn.write
        try:
            result = await apply_write(client, conversation.awb, outcome, payload)
        except (TmsError, ValueError) as exc:
            # FR-4.5 never report a failed write as success
            conversation.needs_human = True
            store().add_timeline(conversation.awb, "WRITEBACK_FAILED", str(exc))
            replies = [HOLDING_MESSAGE]
        else:
            conversation.outcome = outcome
            store().add_timeline(
                conversation.awb,
                f"WRITEBACK_{result.status.upper()}",
                f"{outcome} {result.idempotency_key[:12]}",
            )
            if result.status == "conflict":
                conversation.needs_human = True
                store().add_timeline(
                    conversation.awb, "REATTEMPT_CONFLICT", result.idempotency_key[:12]
                )
                replies = [HOLDING_MESSAGE]

    for reply in replies:
        store().add_message(conversation_id, "agent", reply, language=conversation.language)
    _persist(session)
    if conversation.status == "resolved":
        store().mark_resolved(conversation_id)

    return {"messages": [{"text": reply} for reply in replies]}


# --- ops console (M5) -------------------------------------------------------

STATIC = Path(__file__).parent / "static"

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
                q=q or None,
            )
        ]
    }


@app.get("/api/conversations/{conversation_id}")
def get_conversation(conversation_id: str) -> dict:
    """FR-5.3 transcript, outcome and the per-shipment timeline."""
    row = store().conversation(conversation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="unknown conversation")
    return {
        "conversation": _public(row),
        "messages": store().messages(conversation_id),
        "timeline": store().timeline(row["awb"]),
    }


@app.post("/api/conversations/{conversation_id}/takeover")
def take_over(conversation_id: str) -> dict:
    """FR-5.4 an operator takes the thread; the agent stops sending."""
    row = store().conversation(conversation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="unknown conversation")
    store().update_conversation(conversation_id, human_takeover=1, needs_human=1)
    store().add_timeline(row["awb"], "HUMAN_TAKEOVER", conversation_id)
    return {"conversation": _public(store().conversation(conversation_id))}


@app.post("/api/conversations/{conversation_id}/reply")
def ops_reply(conversation_id: str, body: NewMessage) -> dict:
    """An operator replies by hand. Taking over is implied."""
    row = store().conversation(conversation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="unknown conversation")
    store().update_conversation(conversation_id, human_takeover=1, needs_human=1)
    store().add_message(conversation_id, "ops", body.text, language=row.get("language"))
    store().add_timeline(row["awb"], "OPS_REPLY", conversation_id)
    return {"messages": store().messages(conversation_id)}


@app.get("/api/metrics")
def get_metrics() -> dict:
    """FR-5.5 contacted, resolved, rescued %, time to resolve, Rs per rescue."""
    return store().metrics()


@app.get("/guardrails")
def guardrails_page() -> FileResponse:
    """FR-5.7 the judge-facing page: every protection and where it is enforced."""
    return FileResponse(STATIC / "guardrails.html")


@app.get("/")
def console_page() -> FileResponse:
    return FileResponse(STATIC / "console.html")


@app.get("/chat")
def chat_page() -> FileResponse:
    return FileResponse(STATIC / "chat.html")
