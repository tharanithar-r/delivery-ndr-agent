"""Shared test helpers. Nothing here sleeps for real."""

from __future__ import annotations

import httpx

from app.tms import RateLimiter, TmsClient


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
