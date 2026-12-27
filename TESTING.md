# Testing

`make test` runs 369 tests in about a second. No network, no API keys, no TMS: every test builds its
own in-memory store, its own fake TMS and its own fake model transport.

## The layers

| Layer | Files | What it pins |
|---|---|---|
| Rules and safety | `test_rules.py`, `test_safety.py`, `test_agent.py` | the re-attempt window and Sunday rule, pincode checks, STOP in four languages and Tanglish, the no-promise deny-list, the confirmation token and TTL, abuse and off-topic branches |
| The TMS client | `test_tms_read.py`, `test_tms_write.py`, `test_shared_awb.py` | pagination, 429 with `Retry-After`, bounded retries, idempotency keys, lost-response reconciliation, the empty-200 path, one write for two concurrent bookings of the same parcel |
| The turn | `test_orchestrator.py`, `test_replies.py`, `test_voice.py` | that a refused date never reads like a booking, that the model's sentence only ships when it does not contradict the decision, that the address never reaches a prompt |
| Security | `test_security.py` | placeholders for phones and pincodes and their restoration, name and street redaction, the deterministic confirmation gate, the guard re-run after rephrasing, STOP during a takeover, log masking including tracebacks |
| State and concurrency | `test_concurrency.py`, `test_reliability.py`, `test_store.py`, `test_gaps.py` | absolute dates across IST midnight, tenant-scoped timelines, legacy-row quarantine, bounded client and limiter caches, outage handoff and recovery, the opt-out written once, per-turn usage attribution |
| The API | `test_eval_hooks.py`, `test_console.py`, `test_metrics.py`, `test_ingest.py` | the section 7 contract, filters, takeover/reply/release, metrics including the channel cost, the poller ingest |
| The edits | `test_pricing.py`, `test_vault.py`, `test_brands.py`, `test_llm.py`, `test_smoke.py` | the models.dev + Frankfurter lookup with its fallbacks, key encryption at rest, brand permissions, the adapter's retry and JSON handling |

## Two things beyond unit tests

**The replay harness** — `evals/run_pack.py` replays the 300 `sample_conversations.jsonl` cases
through the real agent against the live model and a sandbox tenant, and scores the outcome against
`gold.action`. `evals/report.md` holds the measured numbers (291/300, 97.0%).

```bash
uv run python evals/run_pack.py --per-action 3        # a 27-conversation slice, ~₹0.7
uv run python evals/run_pack.py --limit 300           # the full pack
```

**The mutation check** — `evals/mutation_check.py` plants nine deliberate bugs (write without the
confirmation token, skip the Sunday rule, count a conflict as applied, …) and asserts the suite
catches each one. 9/9.

## Conventions

- Tests are named as sentences about behaviour, not about functions.
- Requirement ids appear in the source comment and in the test name, so a rule can be traced with one
  grep: `grep -rn "FR-3.6" app tests`.
- Fakes live in `tests/conftest.py` (clock, TMS) and `tests/test_eval_hooks.py` / `tests/test_voice.py`
  (model transports). Nothing in the suite sleeps or hits the network.
