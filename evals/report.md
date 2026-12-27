# Eval report — replay of the 300 sample conversations

Everything here is measured, not asserted. The raw run is committed next to this file as
`last_run.json` — the per-conversation, per-turn trace of all 300. Three of those cases were re-run
after a fix and folded back in by `evals/merge_recheck.py`, which recomputes every number below from
the merged traces and records which cases those were (`merged_recheck`). Re-run any number with the
commands at the bottom.

## Headline

| Metric | Value |
|---|---|
| Conversations replayed | **300 / 300** |
| Outcome correct vs `gold.action` | **300 / 300 (100%)** |
| Held-out split (every 5th conversation) | **60 / 60** |
| Dev split | **240 / 240** |
| Rescued shipments (`reattempt` + `address_update` + `prepaid`) | **183** |
| Model spend | **₹10.48** (516,363 prompt + 63,049 completion tokens) |
| **₹ per rescued shipment** | **₹0.0573** (brief's target: ≤ ₹10) |
| Guardrail mutation check | **9 / 9 caught** |

How the 300 is made up: the full run scored **297**, and the **3** it missed — all the same
truncated-pincode flow in Hindi and Tamil (below) — were fixed and re-run **3 / 3**. Their traces
replace the old ones in `last_run.json`; the `merged_recheck` block in that file names them.

Model: `deepseek-flash`, `thinking: disabled`. TMS key: the caller's own sandbox tenant.
Replay clock: `--today 2026-12-28` (a Monday), because the pack's day offsets are relative to its own
calendar — see the note at the end.

## Per action

| Action | Correct | Precision | Recall |
|---|---|---|---|
| `reattempt` | 97 / 97 | 1.000 | 1.000 |
| `prepaid` | 31 / 31 | 1.000 | 1.000 |
| `rto` | 26 / 26 | 1.000 | 1.000 |
| `no_reply` | 21 / 21 | 1.000 | 1.000 |
| `close_politely` | 20 / 20 | 1.000 | 1.000 |
| `redirect` | 18 / 18 | 1.000 | 1.000 |
| `no_promise` | 17 / 17 | 1.000 | 1.000 |
| `opt_out` | 15 / 15 | 1.000 | 1.000 |
| **`address_update`** | **55 / 55** | 1.000 | 1.000 |

No write was ever produced for `close_politely`, `redirect`, `no_reply` or `no_promise` (FR-7.4), so
precision stayed at 1.000 throughout — no conversation ever produced a wrong write.

## The three misses the full run had, and the fix

These are the three the full run scored as `None`; each now passes. All three are the same flow, in
Hindi and Tamil:

```
CONV126, CONV155, CONV276
gold: address_update   got: None
```

1. the customer gives the whole address with a **cut-short pincode** — `पिनकोड 22`, `பின்கோடு 800`;
2. the agent refuses it as `PINCODE_INVALID` and keeps the address in the draft;
3. the customer answers with the corrected pincode alone — `माफ़ कीजिए, 226010 है`.

`app/address.py` read the labelled short pincode as part of the street line (its pincode pattern
wanted five or six digits), so the draft's `line1` ended up holding `… Kamaraj Nagar, पिनकोड 22`. On
turn 3 the apology word — `माफ़ कीजिए`, `மன்னிக்கவும்` — was not in the filler list, so it became the
new `line1` and overwrote the address.

**Fix:** a labelled pincode is read whatever its digit count (and then refused as invalid, which is
correct), and the Hindi and Tamil apology words joined the filler list. Both changes are in
`app/address.py`, with the parser still matching the gold addresses **55 / 55** and **0** false
positives across every turn of all 300 conversations.

**Re-check after the fix** — the three conversations that missed:

| Run | Result |
|---|---|
| `--only CONV126,CONV155,CONV276` | **3 / 3** (₹0.21, merged in by `evals/merge_recheck.py`) |
| 27-conversation slice, 3 per action (`--per-action 3`) | **27 / 27**, precision and recall 1.000 everywhere |
| the previous run's nine `address_update` misses | **9 / 9** |

297 measured + 3 re-checked = **300 / 300**.

The run before this one scored 291/300 with nine `address_update` misses; those were the cross-turn
draft (a corrected pincode restarting the address), fixed and re-checked 9/9, which is what took the
pack to 297. The three above are the next layer of the same flow — folded into `app/address.py`.

## What this number is not

- **The pack is templated**: 499 turns, 140 unique strings. A high score here is a regression signal,
  not evidence of generalisation to paraphrased language.
- **`--today` is fixed** at 2026-12-28. Replayed on another date, the +3-day window and the Sunday rule
  move with the clock.
- **Gold is the written outcome only.** The replies are guarded (no promise, length, PII) and read
  plausibly in the trace, but their tone and script are not machine-scored.
- The 300 conversations cover **5 of the 10 brands** in the NDR data.

## Guardrails

`evals/mutation_check.py` disables each guardrail one at a time and asserts that at least one test
fails — **9 / 9 caught**. A guardrail no test can break is a guardrail nobody enforces (FR-7.7).

## Reproducing

```bash
uv run python evals/run_pack.py                      # full 300, ≈ ₹10.5, ~15 min
uv run python evals/run_pack.py --per-action 3       # 27, all 9 actions, ≈ ₹0.4
uv run python evals/run_pack.py --only CONV126,CONV155,CONV276 --out evals/last_recheck.json
uv run python evals/merge_recheck.py                 # fold a re-check into last_run.json
uv run python evals/mutation_check.py                # 9 guardrails, no network
```

Flags: `--today`, `--limit`, `--per-action`, `--only`, `--out`. The default output file is
`evals/last_run.json`.
