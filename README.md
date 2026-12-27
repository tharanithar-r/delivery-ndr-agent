# Delivery NDR Rescue
 
An AI agent for cash-on-delivery parcels that fail delivery. It messages the customer in their own language, resolves what can be resolved in chat (a new slot, a corrected address or online payment) and writes the outcome to the TMS so the courier sees it on the next run.
 
**Live demo:** `https://deliverynsr.royalsoftware.in/`
 
| Page | Path |
|---|---|
| Ops console | `/` |
| Customer chat | `/chat` |
| Guardrails | `/guardrails` |
 
## The problem
 
About 18% of COD orders fail on the first attempt. A 40-person desk phones customers from a spreadsheet and reaches about 35% of them, usually after the courier has already flagged the parcel for return. Each return-to-origin costs the brand ₹150–200 in two-way freight. Yet 87% of these failures are not refusals: the customer was simply unreachable when the courier arrived.
 
## How it works
 
**The server decides and the model talks.** Every state-changing turn starts from a deterministic template (`app/replies.py`), which the model rephrases in the customer's language (`app/voice.py`). An `affirm` that the customer's own words do not support is rejected (`app/safety.py:is_affirmative`).
Tests: `tests/test_replies.py`, `tests/test_security.py`
 
**A parcel is never double-booked.** Each intent produces one write with an `Idempotency-Key`. A per-AWB lock covers the read, check and write, and the TMS state is read back before any retry (`app/tms.py`).
Tests: `tests/test_tms_write.py`, `tests/test_shared_awb.py`
 
**Customer data stays away from the model.** Addresses are parsed locally (`app/address.py`). Phone numbers and pincodes are sent as placeholders and restored after parsing. Names and street lines are redacted from prompts, logs and tracebacks.
Tests: `tests/test_security.py`, `tests/test_voice.py`
 
**STOP is final.** Opt-outs in four languages and Tanglish are matched without a model call, including during a takeover. The opt-out is written to the TMS once and the thread becomes read-only.
Tests: `tests/test_safety.py`, `tests/test_reliability.py`
 
**The desk can step in at any point.** The React and MUI console offers live polling, filters, takeover, hand-back, manual replies and a tenant-scoped timeline for each shipment.
Tests: `tests/test_console.py`
 
**Failures are handled openly.** If the model or TMS is down, the customer gets a holding message and the thread goes to the desk with a recorded reason. Only outage handoffs recover automatically.
Tests: `tests/test_reliability.py`
 
## Results
 
| Measure | Result |
|---|---|
| Outcome accuracy, 300 conversations | 300/300 (held-out: 60/60) |
| Cost per rescued shipment | ₹0.0573 (target: ₹10) |
| Guardrail mutation check | 9/9 planted bugs caught |
 
The accuracy figure combines two runs: 297 conversations passed in the full run, and the other three passed when re-run after a fix. `evals/merge_recheck.py` merges the traces. See `evals/report.md`.
 
## Architecture
 
The service runs as a single Python process.
 
```mermaid
flowchart TB
    feed["NDR feed"]
    hooks["Eval hooks and web chat"]
    console["Ops console"]
 
    subgraph app["Single Python process"]
        poller["Poller<br/>app/poller.py"]
        api["FastAPI<br/>app/main.py"]
        orch["Orchestrator<br/>app/orchestrator.py"]
        agent["State machine and rules<br/>app/agent.py, app/rules.py"]
        replies["Replies and rephrasing<br/>app/replies.py, app/voice.py"]
        safety["Safety: PII, STOP, no-promise<br/>app/safety.py, app/address.py"]
        llm["LLM adapter<br/>app/llm.py"]
        tmsc["TMS client<br/>app/tms.py"]
        db[("SQLite store")]
    end
 
    model["OpenAI-compatible endpoint"]
    tms["Sandbox TMS"]
 
    feed --> poller
    hooks --> api
    console --> api
    poller --> db
    poller --> orch
    api --> orch
    orch --> agent
    orch --> replies
    orch --> safety
    orch --> llm
    orch --> tmsc
    orch --> db
    llm --> model
    tmsc --> tms
```
 
## Getting started
 
```bash
cp .env.example .env   # set LLM_BASE_URL, LLM_API_KEY, LLM_MODEL, TMS_BASE_URL, APP_SECRET
uv sync
make web               # builds the console into app/static/app (already committed)
uv run uvicorn app.main:app --port 8000
```
 
The console is then available at `http://127.0.0.1:8000/`.
 
To start a conversation through the eval hook:
 
```bash
curl -s -X POST localhost:8000/api/eval/conversations \
  -H 'content-type: application/json' \
  -d '{"awb":"<AWB>","tms_api_key":"<sandbox key>"}'
```
 
### Docker
 
```bash
docker build -t ndr-agent .
docker run -p 8000:8000 --env-file .env -v ndr-data:/data ndr-agent
```
 
The hosted instance is deployed from the Git repository with Coolify: a Dockerfile build, a volume at `/data`, `SQLITE_PATH=/data/app.db` and `/api/metrics` as the health check.
 
## Testing
 
```bash
make test                                        # 369 tests
make lint                                        # ruff
uv run python evals/run_pack.py --per-action 3   # live replay, about 27 conversations
uv run python evals/mutation_check.py            # checks that planted bugs are caught
```
 
`TESTING.md` explains the strategy. `AGENTS.md` is a short entry point for an agent reviewer.
 
## Design decisions
 
- [0001: Python and FastAPI in one process](docs/adr/0001-one-python-process.md)
- [0002: SQLite over Postgres](docs/adr/0002-sqlite.md)
- [0003: Polling instead of webhooks](docs/adr/0003-polling.md)
- [0004: Rules for dates, pincodes and STOP, the model for language](docs/adr/0004-rules-over-model.md)
- [0005: One OpenAI-compatible adapter](docs/adr/0005-one-llm-adapter.md)
 
## Known limitations
 
- **There is no authentication.** Anyone who can reach the server can use the console, its API and the eval hooks, read transcripts and take over threads. There are no roles or per-tenant access controls on the console. Run it on a private network, or behind an authenticating proxy, before it holds real customer data.
- **Tenant identity is a hash of the TMS key.** Rotating the key splits that tenant's history. A stable tenant ID would need to come from the TMS.
- **The customer chat depends on the eval hook**, so it works only when `EVAL_HOOKS_ENABLED=true`.
- **Operator replies are only recorded in the transcript.** No outbound customer channel is connected.
- **A decision turn takes two model calls**, one to classify and one to rephrase. Unclear turns also take two. On the 27-conversation slice, cost was about ₹0.08 per rescued shipment.
- **Locking is in-process.** Running multiple workers would need a shared lock or a conditional write in the TMS.
 
## Next steps
 
1. Add authentication and per-tenant access control to the console.
2. Replace the in-process AWB lock with a database-backed lock to support multiple workers.
3. Move the poller and reminders into a separate worker so restarts do not delay messages.
 
