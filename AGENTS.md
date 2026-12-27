# AGENTS.md

An NDR-rescue agent for a courier: an LLM reads the customer's message, **code decides every
outcome**, and the outcome is written back to the TMS. Python 3.12 + FastAPI in one process, SQLite,
one OpenAI-compatible LLM adapter, React + MUI console built into `app/static/app`.

## Commands

```bash
uv sync                       # install
make test                     # 369 tests, ~1s, no network
make lint                     # ruff check + format
make web                      # rebuild the console (needs node) into app/static/app
uv run uvicorn app.main:app --port 8000
uv run python evals/run_pack.py --per-action 3    # live replay slice, costs ~₹0.7
```

## Where things live

- `app/agent.py` — conversation state machine, confirmation token, `hand_off`/`hand_back`
- `app/orchestrator.py` — one turn: mask → classify → decide → rephrase → guard
- `app/rules.py`, `app/address.py`, `app/safety.py` — the deterministic rules (dates, pincodes, STOP,
  confirmation, no-promise, PII)
- `app/tms.py` — the only thing that talks to the TMS: rate limit, retries, idempotency, reconcile
- `app/store.py` — SQLite schema, migrations and the metrics
- `app/main.py` — HTTP routes, the eval hooks, the background jobs, handoff bookkeeping
- `tests/` mirrors the modules; `evals/` holds the replay harness and the report

## Conventions that are not obvious

- Requirement ids (`FR-3.6`, `NFR-9`) are in the source comment **and** the test name — grep for them.
- The model never decides a write: an `affirm` is checked against the customer's words, addresses are
  parsed locally, and a rephrased sentence is re-guarded after the call.
- Handoff state is owned by `hand_off()` / `hand_back()` in `app/agent.py`; do not set `needs_human`,
  `status` and `handoff_reason` by hand.
- `app/static/app` is generated. Change `frontend/` then run `make web`.
- Integration points are faked in tests (`conftest.py`, `test_eval_hooks.py`, `test_voice.py`); nothing
  in the suite touches the network.
