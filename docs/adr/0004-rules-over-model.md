# 0004 — deterministic rules for dates, pincodes and STOP; the model handles language

**Decision.** The model reads the customer's message and drafts the wording. Everything that decides
outcomes is code: the re-attempt window and Sunday rule (`app/rules.py`), pincode format and
serviceability, STOP detection (`app/safety.py:is_stop`), the confirmation gate, the no-promise guard,
the address parse (`app/address.py`).

**Why.** The model never sees the validator, so it will happily say "we'll schedule it" about a Sunday
or "confirmed" when nothing was written. Two of the first probes proved exactly that. Rules in code
also mean a check is a test, not a prompt instruction.

**Rejected.** Prompt-only enforcement — the same class of bug, untestable. Letting the model extract
the address — it would put a street address into a third-party prompt, which the brief forbids.

**Accepted cost.** A small amount of machinery per rule (a parser, a token map, an affirmative
matcher) and the wording lives in templates that are then rephrased by the model for warmth. Where
the two disagree the template wins: `app/voice.py:usable` rejects a rephrased sentence that claims
something that did not happen.
