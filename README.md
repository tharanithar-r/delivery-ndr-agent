# Dellivery NDR rescue

An AI agent that messages customers whose cash-on-delivery parcel failed delivery, fixes what can be fixed in chat — a new slot, a corrected address, paying online — and writes the outcome into the TMS so the courier sees it on the next run, in the customer's own language.

**Live:** `LIVE_URL_HERE` — ops console `/`, customer chat `/chat`, guardrails `/guardrails`

> About 18% of COD orders fail on the first attempt. A 40-person desk phones customers from a spreadsheet and reaches about 35% of them, usually after the courier has already flagged the parcel for return. Each return-to-origin costs the brand ₹150–200 in two-way freight, and 87% of these failures are not refusals — the customer was simply not reachable when the courier arrived.

## Engineering highlights

- **The server decides, the model only talks.** Every state-changing turn is built from a deterministic template (`app/replies.py`) and then rephrased by the model in the customer's language (`app/voice.py`); an `affirm` the customer did not actually say is rejected by a word-level gate (`app/safety.py:is_affirmative`). Proof: `tests/test_replies.py`, `tests/test_security.py`.
- **Never double-book a parcel.** One write per intent with an `Idempotency-Key`, a read-back before any retry, a per-AWB lock across the read-check-write, and reconciliation of the TMS state (`app/tms.py`). Proof: `tests/test_tms_write.py`, `tests/test_shared_awb.py`.
- **Customer data never reaches the model.** Addresses are parsed locally (`app/address.py`); phones and pincodes go to the model as placeholders and are restored after parsing; names and street lines are redacted from prompts, logs and tracebacks (`app/safety.py:to_model`, `MaskingFilter`). Proof: `tests/test_security.py`, `tests/test_voice.py`.
- **STOP is final, in four languages and Tanglish.** A deterministic matcher handles the opt-out without a model call, honours it during a takeover, writes it to the TMS once, and makes the thread read-only afterwards (`app/safety.py:is_stop`, `app/main.py`). Proof: `tests/test_safety.py`, `tests/test_reliability.py`.
- **300-conversation replay with real numbers.** Outcome accuracy 291/300 (97.0%), held-out 57/60, ₹0.0315 per rescued shipment against the brief's ₹10 target (`evals/report.md`). Guardrail mutation check: 9/9 caught (`evals/mutation_check.py`).
- **The desk can see everything and take over.** A React + MUI console with live polling, filters over status/reason/outcome/language/brand, takeover, hand-back, manual reply, and a per-shipment timeline scoped to the tenant (`frontend/src`, `app/main.py`). Proof: `tests/test_console.py`.
- **It survives being wrong.** Model and TMS outages degrade to a holding message, hand the thread to the desk with a recorded reason, and recover automatically only from an outage (`app/main.py`, `tests/test_reliability.py`).

## Architecture

```
                  ┌──────────────────────────── one Python process ───────────────────────────┐
  NDR feed ─────▶ │  poller (app/poller.py) ──▶ store (SQLite)                                  │
                  │                                   │                                        │
  eval hooks  ──▶ │  FastAPI (app/main.py) ──▶ orchestrator (app/orchestrator.py)             │
  /api/eval/*     │      │                        │  ├─ agent state machine + rules (app/agent.py, app/rules.py)
  web chat        │      │                        │  ├─ replies (app/replies.py) → voice/rephrase (app/voice.py)
  ops console ──▶ │      │                        │  └─ safety: PII, STOP, no-promise (app/safety.py, app/address.py)
                  │      │                        ▼                                            │
                  │      │                  LLM adapter (app/llm.py) ──▶ any OpenAI-compatible endpoint
                  │      │                        │                                            │
                  │      └─────────────▶ TMS client (app/tms.py) ──▶ sandbox TMS                 │
                  │                            idempotency · retry · 429 · reconcile · per-AWB lock│
                  │  console bundle (frontend/, built to app/static/app)                        │
                  └────────────────────────────────────────────────────────────────────────────┘
```

## Run it

```bash
cp .env.example .env        # LLM_BASE_URL / LLM_API_KEY / LLM_MODEL, TMS_BASE_URL, APP_SECRET
uv sync
make web                    # build the console into app/static/app (already committed)
uv run uvicorn app.main:app --port 8000
```

Open `http://127.0.0.1:8000/` for the console, `/chat` for the customer chat, `/guardrails` for the
reviewer page. Start a conversation through the eval hook:

```bash
curl -s -X POST localhost:8000/api/eval/conversations \
  -H 'content-type: application/json' \
  -d '{"awb":"<AWB>","tms_api_key":"<sandbox key>"}'
```

Docker: `docker build -t ndr-agent . && docker run -p 8000:8000 --env-file .env -v ndr-data:/data ndr-agent`.
On the VPS this runs from the git repo under Coolify: Dockerfile build, volume at `/data`,
`SQLITE_PATH=/data/app.db`, health check `/api/metrics`.

## Tests

```bash
make test          # 369 tests
make lint          # ruff
uv run python evals/run_pack.py --per-action 3    # live replay slice, ~27 conversations
uv run python evals/mutation_check.py             # guardrails: does each planted bug get caught?
```

`TESTING.md` explains the strategy; `AGENTS.md` is the short entry point for an agent reviewer.

## Decisions

- [0001 — Python + FastAPI in one process](docs/adr/0001-one-python-process.md)
- [0002 — SQLite over Postgres](docs/adr/0002-sqlite.md)
- [0003 — polling, not webhooks](docs/adr/0003-polling.md)
- [0004 — deterministic rules for dates, pincodes and STOP; the model handles language](docs/adr/0004-rules-over-model.md)
- [0005 — one OpenAI-compatible adapter](docs/adr/0005-one-llm-adapter.md)

## Known limitations

- **No authentication.** Every route — the ops console, its API and the eval hooks — is open to anyone who can reach the server. The console has no login, no roles and no per-tenant scoping; a conversation id is all it takes to read a transcript or take a thread over. Run the demo on a private network, and put an authenticating proxy in front of it before it holds real customer data.
- **Tenant identity is a hash of the TMS key.** A rotated key looks like a new tenant and splits that tenant's history; a stable tenant id would have to come from the TMS.
- The customer chat page writes through the eval hook, so it only works while `EVAL_HOOKS_ENABLED=true`.
- An operator reply is recorded in the transcript; there is no outbound customer channel behind it.
- **Two model calls per decision turn.** One classifies and extracts, a second rephrases the decision in the customer's language; an unclear turn also makes both. Measured spend on the 27-conversation slice is about ₹0.08 per rescued shipment.
- Locking is in-process. Two workers on the same database would need a shared lock or a conditional write on the TMS side.

## What I'd do next

1. Put real authentication and per-tenant scoping in front of the console, with the TMS key mapped to a verified principal.
2. Replace the in-process AWB lock with a database advisory lock so the app can run more than one worker.
3. Move the reminder and the poller into a worker with its own clock, so a restart never delays a nudge.
4. Close the language gap that remains: Telugu and Kannada script detection, and a native-speaker pass over the Tamil templates.
