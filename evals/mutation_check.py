"""FR-7.7 guardrail mutation check.

Disable one guardrail at a time and assert that at least one test fails. A
guardrail no test catches is a guardrail that is not enforced.

    uv run python evals/mutation_check.py
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from conftest import MUTATIONS  # noqa: E402


def run_suite(mutation: str | None) -> int:
    env = dict(os.environ)
    if mutation:
        env["MUTATE"] = mutation
    else:
        env.pop("MUTATE", None)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    return result.returncode


def main() -> None:
    if run_suite(None) != 0:
        raise SystemExit("the suite is already failing - fix that before mutating")
    print(f"baseline green. mutating {len(MUTATIONS)} guardrails one at a time:\n")

    uncaught: list[str] = []
    for name in MUTATIONS:
        caught = run_suite(name) != 0
        print(f"  {name:22} {'caught by a test' if caught else 'NOT CAUGHT'}")
        if not caught:
            uncaught.append(name)

    print()
    if uncaught:
        raise SystemExit(f"no test catches: {', '.join(uncaught)}")
    print(f"all {len(MUTATIONS)} guardrails are held in place by at least one test")


if __name__ == "__main__":
    main()
