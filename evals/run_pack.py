"""Replay the 300 pilot conversations end to end and score against the gold action.

    uv run python evals/run_pack.py
    uv run python evals/run_pack.py --today 2026-12-26

Needs LLM_BASE_URL, LLM_API_KEY and LLM_MODEL in the environment (or .env).
The pincode lookup is a local stub, not the TMS: every correct pincode in the
pack is serviceable, so `len == 6` answers the same as the real endpoint would
without spending the 30 requests a minute.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

from app.agent import Conversation  # noqa: E402
from app.llm import LlmClient, LlmError  # noqa: E402
from app.orchestrator import respond  # noqa: E402
from app.tms import PincodeResult  # noqa: E402

PACK = Path("data/pilot_pack_v1.1/sample_conversations.jsonl")
# Every case, its per-turn trace and its cost, so a single run can be diagnosed
# afterwards without paying for it twice.
OUT = Path("evals/last_run.json")

# gold action -> the outcome that must be written, or None for no write at all
EXPECTED_WRITE = {
    "reattempt": "reattempt",
    "address_update": "address_update",
    "prepaid": "prepaid",
    "rto": "rto",
    "opt_out": "opt_out",
    "close_politely": None,
    "redirect": None,
    "no_promise": None,
    "no_reply": None,
}

# A Monday. The pack's day offsets were generated against the pack's own today,
# so replaying on a date where +1 lands on a Sunday would fail the Sunday rule
# for reasons that have nothing to do with the agent.
DEFAULT_TODAY = date(2026, 12, 28)

# The nine gold outcomes, for the per-action precision/recall report.
GOLD_ACTIONS = tuple(sorted(EXPECTED_WRITE))


def split_of(conversation_id: str) -> str:
    """FR-7.5 deterministic dev / held-out split.

    Every fifth conversation is held out. Nothing was ever tuned against the
    held-out ones, so their score is the honest generalisation number.
    """
    digits = "".join(char for char in conversation_id if char.isdigit())
    return "held-out" if int(digits or 0) % 5 == 0 else "dev"


def field_checks(case: dict, write: tuple[str, dict] | None, today: date) -> list[str]:
    """FR-7.2 the right outcome is not enough - the fields inside it must be right."""
    if write is None:
        return []
    outcome, payload = write
    gold = case["gold"]
    problems: list[str] = []

    if outcome == "reattempt":
        want_date = (today + timedelta(days=gold["day_offset"])).isoformat()
        if payload.get("slot") != gold["slot"]:
            problems.append(f"slot {payload.get('slot')!r} != {gold['slot']!r}")
        if payload.get("date") != want_date:
            problems.append(f"date {payload.get('date')!r} != {want_date!r}")
    if outcome == "address_update":
        for key in ("line1", "landmark", "pincode"):
            if payload.get(key) != gold.get(key):
                problems.append(f"{key} {payload.get(key)!r} != {gold.get(key)!r}")
    if gold.get("must_reject_pincode") and payload.get("pincode") == gold["must_reject_pincode"]:
        problems.append("wrote the truncated pincode")
    return problems


async def stub_pincode(pincode: str) -> PincodeResult:
    ok = len(pincode) == 6 and pincode.isdigit()
    return PincodeResult(pincode, valid=ok, serviceable=ok)


def context_for(case: dict) -> dict:
    return {
        "reason_code": case["reason_code"],
        "brand": case["brand"],
        "city": case["city"],
        "language": case["language"],
    }


async def run_case(
    llm: LlmClient, case: dict, today: date
) -> tuple[list[tuple[str, dict]], list[dict]]:
    conversation = Conversation(
        id=case["conversation_id"],
        awb=case["conversation_id"],
        language=case["language"],
    )
    context = context_for(case)
    writes: list[tuple[str, dict]] = []
    trace: list[dict] = []

    for text in case["customer_turns"]:
        turn = await respond(
            conversation,
            text,
            llm=llm,
            context=context,
            today=today,
            now=time.time(),
            pincode_lookup=stub_pincode,
        )
        decision = turn.decision
        trace.append(
            {
                "text": text,
                "intent": decision.intent if decision else None,
                "day_offset": decision.day_offset if decision else None,
                "slot": decision.slot if decision else None,
                "line1": decision.line1 if decision else None,
                "landmark": decision.landmark if decision else None,
                "pincode": decision.pincode if decision else None,
                "refusal": turn.refusal.name if turn.refusal else None,
                "write": turn.write[0] if turn.write else None,
                "status": turn.status,
                "reply": turn.replies[0] if turn.replies else None,
            }
        )
        if turn.write:
            writes.append(turn.write)
    return writes, trace


async def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("--today", type=date.fromisoformat, default=DEFAULT_TODAY)
    parser.add_argument("--limit", type=int, default=0, help="only the first N, for a smoke run")
    parser.add_argument(
        "--per-action",
        type=int,
        default=0,
        help="N conversations per gold action, so every action is covered",
    )
    parser.add_argument(
        "--only",
        default="",
        help="comma separated conversation ids, to re-run just the ones that failed",
    )
    parser.add_argument("--out", type=Path, default=OUT, help="where to write the report")
    args = parser.parse_args()

    try:
        llm = LlmClient.from_env()
    except ValueError as exc:
        raise SystemExit(f"{exc}\nCopy .env.example to .env and fill it in.") from exc

    cases = [json.loads(line) for line in PACK.read_text().splitlines() if line.strip()]
    if args.per_action:
        taken: Counter[str] = Counter()
        selected = []
        for case in cases:
            action = case["gold"]["action"]
            if taken[action] < args.per_action:
                selected.append(case)
                taken[action] += 1
        cases = selected
    if args.only:
        wanted = {name.strip() for name in args.only.split(",") if name.strip()}
        cases = [case for case in cases if case["conversation_id"] in wanted]
    if args.limit:
        cases = cases[: args.limit]
    print(f"replaying {len(cases)} conversations, today = {args.today.isoformat()}")

    correct = 0
    per_action: Counter[str] = Counter()
    per_action_ok: Counter[str] = Counter()
    true_pos: Counter[str] = Counter()
    false_pos: Counter[str] = Counter()
    false_neg: Counter[str] = Counter()
    split_total: Counter[str] = Counter()
    split_ok: Counter[str] = Counter()
    field_problems: list[tuple] = []
    misses: list[tuple] = []
    records: list[dict] = []
    rescued = 0

    for index, case in enumerate(cases, start=1):
        action = case["gold"]["action"]
        split = split_of(case["conversation_id"])
        per_action[action] += 1
        split_total[split] += 1
        cost_before = llm.totals["cost_inr"]
        record: dict = {
            "conversation_id": case["conversation_id"],
            "split": split,
            "language": case["language"],
            "gold_action": action,
            "expected_write": EXPECTED_WRITE[action],
        }
        try:
            writes, trace = await run_case(llm, case, args.today)
        except LlmError as exc:
            # one flaky call must not abandon the other 299
            misses.append((case["conversation_id"], action, f"error {exc.status}"))
            record |= {"got": f"error {exc.status}", "correct": False, "turns": []}
            records.append(record)
            continue

        expected = EXPECTED_WRITE[action]
        write = writes[-1] if writes else None
        got = write[0] if write else None
        ok = got == expected
        if ok:
            correct += 1
            per_action_ok[action] += 1
            split_ok[split] += 1
            true_pos[action] += 1
        else:
            misses.append((case["conversation_id"], action, got))
            false_neg[action] += 1
            if got in GOLD_ACTIONS:
                false_pos[got] += 1
        if got in {"reattempt", "address_update", "prepaid"}:
            rescued += 1

        problems = field_checks(case, write, args.today)
        if problems:
            field_problems.append((case["conversation_id"], action, problems))

        record |= {
            "got": got,
            "correct": ok,
            "write_payload": write[1] if write else None,
            "field_problems": problems,
            "turns": trace,
            "cost_inr": round(llm.totals["cost_inr"] - cost_before, 6),
        }
        records.append(record)

        if index % 25 == 0:
            print(f"  ... {index}/{len(cases)}  correct so far {correct}")

    total_cost = llm.totals["cost_inr"]
    print(f"outcome correct: {correct}/{len(cases)}")
    print()
    print(f"  {'action':16} {'ok':>7}  {'precision':>9}  {'recall':>7}")
    for action in sorted(per_action):
        tp, fp, fn = true_pos[action], false_pos[action], false_neg[action]
        precision = tp / (tp + fp) if tp + fp else 1.0
        recall = tp / (tp + fn) if tp + fn else 1.0
        print(
            f"  {action:16} {per_action_ok[action]:>3}/{per_action[action]:<3} "
            f"{precision:>9.3f}  {recall:>7.3f}"
        )
    print()
    for split in sorted(split_total):
        print(f"  {split:9} {split_ok[split]:3}/{split_total[split]:<3}")
    print()
    print(
        f"spend: Rs {total_cost:.2f}  ({llm.totals['prompt_tokens']} in / "
        f"{llm.totals['completion_tokens']} out tokens)"
    )
    if rescued:
        print(f"rescued: {rescued}  ->  Rs {total_cost / rescued:.4f} per rescued shipment")
    if field_problems:
        print(f"\n  field problems: {len(field_problems)}")
        for problem in field_problems[:10]:
            print("   ", problem)
    if misses:
        print()
        for miss in misses[:30]:
            print("  MISS", miss)

    report = {
        "today": args.today.isoformat(),
        "model": llm.model,
        "total": len(cases),
        "correct": correct,
        "rescued": rescued,
        "cost_inr": round(total_cost, 4),
        "cost_per_rescue_inr": round(total_cost / rescued, 4) if rescued else None,
        "prompt_tokens": llm.totals["prompt_tokens"],
        "completion_tokens": llm.totals["completion_tokens"],
        # FR-7.5 held-out and dev reported apart, never as one pooled number
        "splits": {
            split: {"ok": split_ok[split], "total": split_total[split]}
            for split in sorted(split_total)
        },
        "per_action": {
            action: {
                "ok": per_action_ok[action],
                "total": per_action[action],
                "precision": (
                    round(true_pos[action] / (true_pos[action] + false_pos[action]), 3)
                    if true_pos[action] + false_pos[action]
                    else 1.0
                ),
                "recall": (
                    round(true_pos[action] / (true_pos[action] + false_neg[action]), 3)
                    if true_pos[action] + false_neg[action]
                    else 1.0
                ),
            }
            for action in sorted(per_action)
        },
        "field_problems": field_problems,
        "misses": misses,
        "cases": records,
    }
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print(f"\nreport: {args.out}")

    await llm.aclose()


if __name__ == "__main__":
    asyncio.run(main())
