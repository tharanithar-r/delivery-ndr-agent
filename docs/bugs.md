# Bugs that bit

Two that changed the architecture, and a short list of the rest.

## 1. The model promised a booking the server had refused

**What broke.** A customer asked for a Sunday. `app/rules.py` refused the date, correctly — but the
reply the customer saw still said *"we'll schedule it"*. The same thing happened on a confirmation
with no pending proposal: the model said "confirmed", nothing was written.

**Why.** `_reply(decision, fallback)` preferred the model's own text and only fell back to the
template when the model returned nothing. The model never sees the validator, so it cannot narrate a
decision it does not know about.

**Fix.** Every turn that changes or refuses state is now built from a deterministic template
(`app/replies.py`, five languages), and the model's only job is to rephrase that sentence in the
customer's language (`app/voice.py`). A rephrased sentence is rejected if it claims something that did
not happen — `usable()` blocks success words when `turn.write is None` — and the guard runs again on
the final text. Commit `f79511b`.

**Regression tests.** `tests/test_replies.py` asserts the Sunday refusal never contains the word
"schedule" in en/hi/hinglish/ta and does contain both dates; `tests/test_voice.py` asserts a
"Booked!" rephrase of a pending proposal falls back to the template.

## 2. Two conversations could both book the same parcel

**What broke.** Two re-attempt requests for the same AWB both read an empty `next_attempt`, both
POSTed, and the courier would have had the shipment twice. Reproduced with a barrier on the two GETs:
2 POSTs, 2 `applied`, 2 `REATTEMPT_SCHEDULED` events.

**Why.** `TmsClient.reattempt()` read the shipment, checked it, and wrote — with no lock, so the
read-check-write sequence could interleave between two coroutines.

**Fix.** An `asyncio.Lock` per AWB held across the whole sequence (`app/tms.py:_lock_for`). The first
caller wins, the second sees the booking and returns `conflict`. Commit `738ec59`.

**Regression test.** `tests/test_shared_awb.py` runs two concurrent `reattempt` calls with a handler
that awaits inside the request so the reads really overlap, and asserts exactly one POST and one
`REATTACHED_SCHEDULED`-style event. Verified by disabling the lock: the test fails with two writes.

## The rest, in one line each

| Bug | Cause | Fix | Where |
|---|---|---|---|
| Blank customer message got a 200 and a reply | no input check before the model | 422 before any call | `app/main.py`, `tests/test_eval_hooks.py` |
| Chat draft followed the operator into another thread | one draft per page | drafts keyed by conversation id | `frontend/src/pages/ChatPage.tsx` |
| A failed opt-out answered "our delivery team will call you" | the generic write-failure branch | opt-out failures say nothing | `app/main.py`, `tests/test_reliability.py` |
| A failed opt-out left the thread outside the human queue | `status` stayed `opted_out` | one `hand_off()` sets flag, status and reason together | `app/agent.py`, `tests/test_reliability.py` |
| An ops reply could message an opted-out customer | the manual route had no check | 409 on reply/takeover/release for opted-out | `app/main.py`, `tests/test_reliability.py` |
| "tomorrow" said before midnight became the day after | the draft stored a relative offset | the draft stores the absolute date | `app/agent.py`, `tests/test_concurrency.py` |
| Two tenants' same-AWB timelines mixed | the timeline was keyed by AWB only | tenant hash on every event, strict reads, legacy rows quarantined | `app/store.py`, `tests/test_concurrency.py` |
| Concurrent turns over-billed usage | the turn differenced a shared total | each completion reports its own usage | `app/main.py`, `tests/test_concurrency.py` |
| `NaN` from the model became a 500 | `int(float('nan'))` | non-finite values rejected, parse guarded | `app/agent.py`, `tests/test_security.py` |
