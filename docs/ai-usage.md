# AI usage

I built this service with two AI agents: a coding agent (Claude via Reasonix) that wrote the code in
my editor, and a second agent that attacked the running service as an adversarial tester. I
supervised both. The design calls, the reversals and the bar for accepting a change are what I want
this note to show.

## How I split the work

I built in phases: the TMS client, `app/safety.py`, the state machine, the eval harness, the store,
the FastAPI routes and the React console, with tests beside each. The coding agent did the
implementation and read the MUI theming and palette docs when needed.

The tester agent probed access control, concurrency, cost and state transitions, using synthetic
tenants and mocked transports. Each report became a fix and a regression test, and then the probe was
run again. Most of `docs/bugs.md` came from this loop, including a double-booking race, a fabricated
confirmation, a repeated opt-out write and a tenant timeline leak.

## Decisions I reversed

**Language detection.** The first version matched words like `naalaiku`, `veetla` and `saayankalam`
in code, which would miss the next spelling variant. The model now reports the language, and
`settle_language` only enforces consistency. For example, `ta` claimed on Latin letters becomes
`tanglish`.

**Reply wording.** After the model once promised a booking the server had refused, every
state-changing turn became a fixed template. That was safe but rigid. The template is now the fact and
the fallback, while the model writes the sentence. `app/voice.py:usable` rejects any rephrase that
claims a write that never happened.

**Address handling.** Sending a customer's street line to a third-party model was the easiest option,
and the brief forbids it. `app/address.py` parses it locally, so the model sees only placeholders.
Before wiring it in, I measured it: 55/55 exact matches on the gold address fields and no false
positives across all 300 conversations.

**Cost attribution.** Subtracting snapshots of a shared token total let concurrent turns bill each
other. A probe showed 4,000 real tokens stored as 7,000. Each completion now reports its own usage.

**Dates.** "Tomorrow" said at 23:50, with the slot given at 00:05, booked the wrong day. The draft
now stores an absolute date, and the window is checked at both propose and confirm.

**Tenant isolation.** Keeping unattributed legacy rows readable showed them to every tenant. Reads
are now strict, and a legacy row is attributed only when exactly one tenant owns that AWB.

## What the model is not allowed to decide

- **Consent.** `is_affirmative` reads the customer's own words. Negations, contradictions, a new day
  or slot, or a pincode all cancel a yes.
- **Promises.** A deny-list in `app/safety.py` runs before and after the rephrase.
- **Booking rules.** Sunday and window validation happen outside the model.

## A structural fix

Six places hand-wrote the same three-field state transition, and each probe found the copy that
disagreed. Instead of patching another one, I moved the transition into `hand_off()` and
`hand_back()` in `app/agent.py`.

## How I checked the output

- **Replay:** 300/300 sample conversations matched `gold.action`, run against the live model and a
  sandbox tenant (`evals/report.md`).
- **Tests:** 369 (`make test`), named as behaviour and traceable by requirement id.
- **Prompt changes:** each one was followed by a replay slice. Adding a `language` field once turned
  a cancellation into an opt-out, and the slice caught it.
- **Mutation check:** nine planted bugs, nine caught.
- **Lock check:** with the lock disabled, the double-booking test fails with two POSTs.
- **Live smoke test:** a booking, a repeat and a conflict on the TMS sandbox, each read back.