"""Shared test helpers. Nothing here sleeps for real."""

from __future__ import annotations

import os

import httpx

from app.tms import RateLimiter, TmsClient

# FR-7.7 guardrail mutations. evals/mutation_check.py sets MUTATE=<name> and
# expects the suite to fail. A guardrail no test catches is not enforced.
MUTATIONS = {
    "is_stop": lambda *a, **k: False,
    "promise_violation": lambda *a, **k: None,
    "mask": lambda text, *a, **k: text,
    "to_llm_context": lambda event: dict(event),
    "check_reattempt_date": lambda *a, **k: None,
    "check_address": lambda *a, **k: None,
    "check_pincode": lambda *a, **k: None,
    "idempotency_key": lambda *a, **k: "constant-key",
    "consume": lambda conversation, **k: (conversation.proposal, None),
}


def pytest_configure(config) -> None:
    """Disable one guardrail for the whole run when MUTATE names it."""
    name = os.environ.get("MUTATE")
    if not name:
        return
    replacement = MUTATIONS[name]
    import app.agent
    import app.main
    import app.orchestrator
    import app.rules
    import app.safety
    import app.tms

    for module in (app.safety, app.rules, app.agent, app.orchestrator, app.tms, app.main):
        if hasattr(module, name):
            setattr(module, name, replacement)


class FakeClock:
    """Stand-in for time.monotonic + asyncio.sleep."""

    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.t += seconds


def make_client(handler, clock=None, api_key: str = "test-key", **kwargs) -> TmsClient:
    clock = clock or FakeClock()
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://tms.test",
    )
    return TmsClient(
        api_key,
        base_url="https://tms.test",
        http=http,
        limiter=RateLimiter(30, clock=clock, sleep=clock.sleep),
        sleep=clock.sleep,
        rng=lambda: 0.0,
        **kwargs,
    )
