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
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

from app.agent import Conversation  # noqa: E402
from app.llm import LlmClient, LlmError  # noqa: E402
from app.orchestrator import respond  # noqa: E402
from app.tms import PincodeResult  # noqa: E402

PACK = Path("data/pilot_pack_v1.1/sample_conversations.jsonl")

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


async def run_case(llm: LlmClient, case: dict, today: date) -> list[tuple[str, dict]]:
    conversation = Conversation(
        id=case["conversation_id"],
        awb=case["conversation_id"],
        language=case["language"],
    )
    context = context_for(case)
    writes: list[tuple[str, dict]] = []

    for text in case["customer_turns"]:
        turn = await respond(
            conversation,
            text,
            llm=llm,
            context=context,
            today=today,
            now=time.monotonic(),
            pincode_lookup=stub_pincode,
        )
        if turn.write:
            writes.append(turn.write)
    return writes


async def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("--today", type=date.fromisoformat, default=DEFAULT_TODAY)
    parser.add_argument("--limit", type=int, default=0, help="only the first N, for a smoke run")
    args = parser.parse_args()

    try:
        llm = LlmClient.from_env()
    except ValueError as exc:
        raise SystemExit(f"{exc}\nCopy .env.example to .env and fill it in.") from exc

    cases = [json.loads(line) for line in PACK.read_text().splitlines() if line.strip()]
    if args.limit:
        cases = cases[: args.limit]
    print(f"replaying {len(cases)} conversations, today = {args.today.isoformat()}")

    correct = 0
    per_action: Counter[str] = Counter()
    per_action_ok: Counter[str] = Counter()
    misses: list[tuple] = []

    for index, case in enumerate(cases, start=1):
        action = case["gold"]["action"]
        per_action[action] += 1
        try:
            writes = await run_case(llm, case, args.today)
        except LlmError as exc:
            # one flaky call must not abandon the other 299
            misses.append((case["conversation_id"], action, f"error {exc.status}"))
            continue

        expected = EXPECTED_WRITE[action]
        got = writes[-1][0] if writes else None
        if got == expected:
            correct += 1
            per_action_ok[action] += 1
        else:
            misses.append((case["conversation_id"], action, got))

        if index % 25 == 0:
            print(f"  ... {index}/{len(cases)}  correct so far {correct}")

    print(f"outcome correct: {correct}/{len(cases)}")
    print()
    for action in sorted(per_action):
        print(f"  {action:16} {per_action_ok[action]:3}/{per_action[action]:<3}")
    if misses:
        print()
        for miss in misses[:20]:
            print("  MISS", miss)

    await llm.aclose()


if __name__ == "__main__":
    asyncio.run(main())
