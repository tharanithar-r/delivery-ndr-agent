"""TMS read client.

FR-2.1 retries with exponential backoff and jitter
FR-2.2 one rate limit bucket per API key, honouring Retry-After
FR-2.3 paginated NDR listing and a single lookup by AWB
FR-3.4 / D-3 shipment state and pincode serviceability
"""

from __future__ import annotations

import asyncio
import random
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx

TMS_BASE_URL = "https://d2fx6o52qv8n2b.cloudfront.net"
RATE_PER_MIN = 30
PINCODE_RE = re.compile(r"\d{6}")


@dataclass(frozen=True)
class PincodeResult:
    """D-3 the pincode endpoint answers 200 even for an invalid pincode.

    `valid` is format-validity only. `serviceable` is whether a courier
    actually covers the pincode, and it is the gate for an address write:
    the TMS answers valid=true, serviceable=false for a well-formed
    pincode nobody delivers to.
    """

    pincode: str
    valid: bool
    serviceable: bool


class TmsError(Exception):
    """A TMS response the client will not retry, or gave up retrying."""

    def __init__(self, status: int, code: str = "HTTP_ERROR", message: str = "") -> None:
        super().__init__(f"TMS {status} {code}: {message}".rstrip(": "))
        self.status = status
        self.code = code
        self.message = message


class RateLimiter:
    """One request per interval, per key.

    FR-2.2. The TMS allows 30 requests per minute per key. A minimum
    interval is stricter than a token bucket: no burst, so no rolling
    minute can ever exceed the limit.
    """

    def __init__(
        self,
        per_minute: int = RATE_PER_MIN,
        *,
        clock=time.monotonic,
        sleep=asyncio.sleep,
    ) -> None:
        self.interval = 60.0 / per_minute
        self._clock = clock
        self._sleep = sleep
        self._next: dict[str, float] = {}

    async def acquire(self, key: str) -> None:
        now = self._clock()
        ready = self._next.get(key, now)
        if ready > now:
            await self._sleep(ready - now)
            now = self._clock()
        self._next[key] = max(now, ready) + self.interval

    def pause(self, key: str, seconds: float) -> None:
        """FR-2.2. A 429 pauses the whole key, not just the call that got it."""
        self._next[key] = max(self._next.get(key, 0.0), self._clock() + seconds)


# Shared so every code path that touches the same API key shares its bucket.
_DEFAULT_LIMITER = RateLimiter()


def _retry_after(response: httpx.Response) -> float:
    # Numeric seconds only. Add HTTP-date parsing if the TMS ever sends one.
    try:
        return max(0.0, float(response.headers["retry-after"]))
    except (KeyError, TypeError, ValueError):
        return 1.0


def _error(response: httpx.Response) -> TmsError:
    try:
        body = response.json().get("error") or {}
    except ValueError:
        body = {}
    return TmsError(
        response.status_code,
        body.get("code", "HTTP_ERROR"),
        body.get("message", ""),
    )


class TmsClient:
    """Reads from the TMS. Writes arrive in a later phase."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = TMS_BASE_URL,
        http: httpx.AsyncClient | None = None,
        limiter: RateLimiter | None = None,
        max_attempts: int = 4,
        backoff_base: float = 0.5,
        sleep=asyncio.sleep,
        rng=random.random,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self._http = http or httpx.AsyncClient(base_url=self.base_url, timeout=15.0)
        self.limiter = limiter or _DEFAULT_LIMITER
        self.max_attempts = max_attempts
        self.backoff_base = backoff_base
        self._sleep = sleep
        self._rng = rng

    async def _backoff(self, attempt: int) -> None:
        # FR-2.1 exponential backoff with full jitter
        await self._sleep(self._rng() * self.backoff_base * 2**attempt)

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """One GET, retried per FR-2.1 on 5xx, 429 and transport errors."""
        last: Exception | None = None
        for attempt in range(self.max_attempts):
            await self.limiter.acquire(self.api_key)
            try:
                response = await self._http.get(
                    path,
                    params=params,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
            except httpx.TransportError as exc:
                last = exc
                if attempt + 1 < self.max_attempts:
                    await self._backoff(attempt)
                continue

            if response.status_code == 429:
                # FR-2.2 honour Retry-After, and hold every caller on this key
                self.limiter.pause(self.api_key, _retry_after(response))
                last = _error(response)
                continue
            if response.status_code >= 500:
                last = _error(response)
                if attempt + 1 < self.max_attempts:
                    await self._backoff(attempt)
                continue
            if response.status_code >= 400:
                raise _error(response)
            return response.json()

        raise last or TmsError(0, "RETRIES_EXHAUSTED", f"{path} failed")

    async def list_ndr(
        self,
        *,
        status: str = "open",
        per_page: int = 50,
    ) -> AsyncIterator[dict[str, Any]]:
        """FR-2.3 walk next_page until it is null or absent."""
        page: int | None = 1
        while page is not None:
            body = await self._get(
                "/v1/ndr",
                {"status": status, "page": page, "per_page": per_page},
            )
            for event in body.get("data") or []:
                yield event
            page = body.get("next_page")

    async def get_ndr(self, awb: str) -> dict[str, Any] | None:
        """FR-2.3 single lookup. None when the TMS has no NDR for that AWB."""
        body = await self._get("/v1/ndr", {"awb": awb})
        data = body.get("data") or []
        return data[0] if data else None

    async def get_shipment(self, awb: str) -> dict[str, Any]:
        """FR-2.5 shipment state: status, next_attempt, opted_out, timeline.

        Raises TmsError(404) when the TMS has no such shipment.
        """
        return await self._get(f"/v1/shipments/{awb}")

    async def get_pincode(self, pincode: str) -> PincodeResult:
        """FR-3.4 / D-3 serviceability.

        Checked locally first: the TMS answers 404, not 200, for a pincode
        that is not six digits, so a malformed one is rejected without a
        request. The endpoint answers 200 for a well-formed pincode that is
        invalid or unserviceable, so never trust the status code.
        """
        if not PINCODE_RE.fullmatch(pincode):
            return PincodeResult(pincode, valid=False, serviceable=False)
        body = await self._get(f"/v1/pincodes/{pincode}")
        return PincodeResult(
            pincode=str(body.get("pincode") or pincode),
            valid=bool(body.get("valid")),
            serviceable=bool(body.get("serviceable")),
        )

    async def aclose(self) -> None:
        await self._http.aclose()
