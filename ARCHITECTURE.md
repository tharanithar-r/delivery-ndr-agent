# Architecture

I kept the system deliberately small: one Python process, one SQLite file and one OpenAI-compatible adapter. The principle behind it is simple. **The model reads the customer's message, but code decides every outcome** and writes it to the TMS.

## System overview

```mermaid
flowchart TB
    feed["TMS NDR feed"]
    clients["Web chat, ops console and eval hooks"]

    subgraph app["Single process"]
        poller["Poller<br/>app/poller.py"]
        api["FastAPI routes<br/>app/main.py"]
        orch["Orchestrator<br/>orchestrator.respond"]
        rules["Decision and rules<br/>app/agent.py, app/rules.py"]
        safety["Safety<br/>app/safety.py, app/address.py"]
        voice["Rephrase and re-check<br/>app/voice.py"]
        llm["LLM adapter<br/>app/llm.py"]
        tmsc["TMS client<br/>app/tms.py"]
        store[("SQLite<br/>app/store.py")]
    end

    provider["LLM provider"]
    tms["TMS"]

    feed --> poller --> store
    clients --> api --> orch
    orch --> safety
    orch --> rules
    orch --> voice
    orch --> llm --> provider
    orch --> tmsc --> tms
    orch --> store
```

The React console and chat are built from `frontend/` into `app/static/app` and served by the same process.

## How a customer turn works

The eval hook, web chat and console all go through `app/orchestrator.py:respond`, so the same rules apply however a message arrives.

```mermaid
sequenceDiagram
    participant C as Customer
    participant O as Orchestrator
    participant M as Model
    participant T as TMS

    C->>O: Message
    O->>O: Mask personal data
    O->>M: Classify and extract
    M-->>O: JSON
    O->>O: Decide the outcome
    opt State change confirmed
        O->>T: Write
        T-->>O: Result
    end
    O->>M: Rephrase the decision
    M-->>O: Sentence
    O->>O: Check it against the decision
    O-->>C: Reply
```

A decision turn uses two model calls: one to understand the message and one to phrase the answer. The phrased sentence is sent only if it does not contradict the decision (`app/voice.py:usable`).

## Boundaries I enforce

- **One entry point for turns.** `orchestrator.respond` is the only path a customer turn can take.
- **One door to the TMS.** Only `app/tms.py` talks to it. Rate limiting (30 requests per minute per key), retries, idempotency keys, read-back reconciliation and the per-AWB lock all live there.
- **Safety rules in code.** `app/safety.py` and `app/address.py` hold STOP handling, the confirmation gate, the no-promise deny-list, phone and pincode placeholders and local address parsing.

## Data model

The database path is set by `SQLITE_PATH` (`/data/app.db` in the container). `app/store.py` creates and migrates all five tables. `_migrate()` adds columns missing from older databases and is covered by an upgrade test.

| Table | Key | Contents |
|---|---|---|
| `ndr_event` | `awb` | The NDR as polled: brand, reason code, courier remark, attempt, payment mode |
| `conversation` | `id`, indexed by `awb` | Live session state, detailed below |
| `message` | auto id, indexed by `conversation_id` | Each turn: role (agent, customer, ops), text, language, guard verdict |
| `timeline_event` | auto id, indexed by `(tenant, awb, id)` | Audit trail: openings, refusals, write-back results, takeover, release, reminders, opt-outs |
| `usage` | `conversation_id` | Model, prompt and completion tokens, and cost in rupees |

A `conversation` row holds:

- **Status:** `status`, `outcome`, `needs_human`, `handoff_reason`, `human_takeover`, `opted_out`, `reminder_sent`
- **Context:** `tenant` (a hash of the TMS key), `brand`, `reason_code`, `language`, the allow-listed LLM `context`
- **Work in progress:** the pending `proposal` and `draft`, and the encrypted `api_key`
- **Timing:** `opened_at`, `resolved_at`

### Design choices

- **Sessions survive restarts.** I persist the session and not just the transcript. The API key (encrypted with `APP_SECRET`), context, proposal and draft let a redeployed container resume with the pending confirmation intact.
- **Timelines are isolated by tenant.** Two TMS keys can carry the same AWB, so reads use `(awb, tenant)`. Rows older than tenancy are attributed only when a single tenant owns the AWB; otherwise they stay quarantined.
- **Cost follows the call.** Usage is recorded per completion, so concurrent turns cannot bill each other's tokens.
- **Metrics are derived from the tables**, not from separate counters that can drift. They cover contacted, resolved and rescued conversations, median time to resolve and cost per rescue (model spend plus the flat per-message channel cost).

## Trade-offs

Each decision has a cost, and I chose to accept these.

| Decision | Alternative rejected, and why | Cost accepted |
|---|---|---|
| [Python and FastAPI in one process](docs/adr/0001-one-python-process.md) | A web and worker split would make write-before-response eventual | An in-process lock |
| [SQLite](docs/adr/0002-sqlite.md) | Postgres adds a second container for hundreds of rows | One connection behind a lock, hand-written migrations |
| [Polling](docs/adr/0003-polling.md) | Webhooks, leaving two ingestion paths to keep in step | Up to one poll interval of delay |
| [Rules for dates, pincodes and STOP](docs/adr/0004-rules-over-model.md) | Prompt-only enforcement was untestable and failed early probes | Rules to maintain in code; the model handles language only |
| [One OpenAI-compatible adapter](docs/adr/0005-one-llm-adapter.md) | A separate SDK for each provider | Provider quirks handled through `LLM_EXTRA_BODY` |

Two further choices are not recorded as ADRs:

- **Addresses are parsed in code.** The model sees only placeholders. Before this parser replaced model extraction, I measured it at 55/55 exact on the gold address fields.
- **The model owns the wording, the code owns the facts.** Customers get a natural sentence in their own language, checked so it cannot claim something the server did not do.