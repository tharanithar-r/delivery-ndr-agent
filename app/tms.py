"""TMS client.

FR-2.1 retries with exponential backoff and jitter
FR-2.2 one rate limit bucket per API key, honouring Retry-After
FR-2.3 paginated NDR listing and a single lookup by AWB
FR-2.4 one deterministic idempotency key per logical action
FR-2.5 a lost write response is reconciled by reading the shipment back
FR-2.6 a re-attempt is never written over a different one
FR-3.4 / D-3 shipment state and pincode serviceability
FR-4.2 the right endpoint per outcome
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
import time
from collections.abc import AsyncIterator, Callable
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


@dataclass(frozen=True)
class WriteResult:
    """Outcome of one write attempt.

    `applied`     the TMS answered 2xx
    `reconciled`  the intent is visible on the shipment, but no 2xx was seen
                  - the response was lost, or the write was already done
    `conflict`    refused to write: the shipment already carries a different
                  re-attempt (FR-2.6). Needs a human.
    """

    action: str
    idempotency_key: str
    status: str
    attempts: int = 0
    response: dict[str, Any] | None = None
    shipment: dict[str, Any] | None = None


def idempotency_key(api_key: str, awb: str, action: str, payload: dict[str, Any]) -> str:
    """FR-2.4 deterministic from the logical action, never a fresh uuid per try.

    Retrying the same intent reuses the key so the TMS dedupes it. Changing
    the slot or the address changes the key, because that is a new intent.

    `note` is excluded: it is annotation, not intent, and a retry with a
    reworded note must not read as a second booking. The tenant hash keeps
    two API keys from colliding on the same key space.
    """
    semantic = {k: v for k, v in payload.items() if k != "note"}
    canonical = json.dumps(
        {
            "tenant": hashlib.sha256(api_key.encode()).hexdigest()[:8],
            "awb": awb,
            "action": action,
            "payload": semantic,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


Matcher = Callable[[dict[str, Any], dict[str, Any]], bool]


def matches_reattempt(shipment: dict[str, Any], payload: dict[str, Any]) -> bool:
    return shipment.get("next_attempt") == {"date": payload["date"], "slot": payload["slot"]}


def matches_address(shipment: dict[str, Any], payload: dict[str, Any]) -> bool:
    # The TMS keeps the landmark on the address, so all three are comparable.
    address = shipment.get("address") or {}
    return (
        address.get("line1") == payload["line1"]
        and address.get("landmark") == payload["landmark"]
        and address.get("pincode") == payload["pincode"]
    )


def matches_prepaid(shipment: dict[str, Any], payload: dict[str, Any]) -> bool:
    # The TMS parks the shipment at PREPAID_PENDING and sends a payment link.
    return shipment.get("payment_mode") in {"PREPAID", "PREPAID_PENDING"}


def matches_rto(shipment: dict[str, Any], payload: dict[str, Any]) -> bool:
    return shipment.get("status") == "RTO_CONFIRMED"


def matches_opt_out(shipment: dict[str, Any], payload: dict[str, Any]) -> bool:
    return shipment.get("opted_out") is True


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

    MAX_BUCKETS = 32

    def _forget_idle(self, now: float, keep: str) -> None:
        """Drop buckets whose interval has passed - they limit nothing.

        A bucket still inside its interval is never touched, so an active key
        keeps its pacing; only keys that have gone quiet are forgotten.
        """
        if len(self._next) <= self.MAX_BUCKETS:
            return
        for key, ready in list(self._next.items()):
            if key != keep and ready <= now:
                self._next.pop(key, None)

    async def acquire(self, key: str) -> None:
        while True:
            now = self._clock()
            ready = self._next.get(key, now)
            if ready <= now:
                # No await between the read and the write, so this is atomic
                # in the event loop: two callers can never claim one slot.
                self._next[key] = now + self.interval
                self._forget_idle(now, key)
                return
            # Re-read after sleeping. Another caller may have pushed the
            # bucket forward while this one waited, and a stale `ready`
            # would let both fire at the same instant.
            await self._sleep(ready - now)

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


def _body(response: httpx.Response) -> dict[str, Any] | None:
    """The response body, or None when it is not a readable JSON object.

    A 200 with nothing in it is not a success we can believe: the write may
    have committed and the answer been lost on the way back.
    """
    try:
        body = response.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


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
        # One lock per AWB, so two turns cannot both read "no booking yet" and
        # then both write one. Single process only - a second worker would need
        # a shared lock or a conditional write on the TMS side.
        self._shipment_locks: dict[str, asyncio.Lock] = {}

    def _lock_for(self, awb: str) -> asyncio.Lock:
        lock = self._shipment_locks.get(awb)
        if lock is None:
            lock = self._shipment_locks[awb] = asyncio.Lock()
        return lock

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
                # a read that never answered is a TMS failure like any other
                last = TmsError(0, "TRANSPORT", f"{type(exc).__name__}: {exc}")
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
            body = _body(response)
            if body is None:
                # retry a malformed answer like a 5xx, then give up with a
                # typed error rather than a JSONDecodeError
                last = TmsError(
                    response.status_code, "BAD_RESPONSE", f"{path} returned no readable body"
                )
                if attempt + 1 < self.max_attempts:
                    await self._backoff(attempt)
                continue
            return body

        raise (
            last
            if isinstance(last, TmsError)
            else TmsError(0, "RETRIES_EXHAUSTED", f"{path} failed")
        )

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

    async def _reconcile(
        self, awb: str, matcher: Matcher, payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        """FR-2.5 read the shipment back and compare observed state to intent."""
        try:
            shipment = await self.get_shipment(awb)
        except TmsError:
            return None
        return shipment if matcher(shipment, payload) else None

    async def _write(
        self,
        awb: str,
        action: str,
        endpoint: str,
        payload: dict[str, Any],
        matcher: Matcher,
        *,
        key_payload: dict[str, Any] | None = None,
    ) -> WriteResult:
        """POST one write, retrying with the same idempotency key.

        FR-2.4 a retry of the same intent reuses the key.
        FR-2.5 a timeout or 5xx does not mean the write failed, so the
        shipment is read back before retrying. Never assume, always look.
        """
        key = idempotency_key(self.api_key, awb, action, key_payload or payload)
        last: Exception | None = None

        for attempt in range(self.max_attempts):
            await self.limiter.acquire(self.api_key)
            try:
                response = await self._http.post(
                    f"/v1/shipments/{awb}/{endpoint}",
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Idempotency-Key": key,
                    },
                )
            except httpx.TransportError as exc:
                last = TmsError(0, "TRANSPORT", f"{type(exc).__name__}: {exc}")
                if found := await self._reconcile(awb, matcher, payload):
                    return WriteResult(action, key, "reconciled", attempt + 1, None, found)
                if attempt + 1 < self.max_attempts:
                    await self._backoff(attempt)
                continue

            if response.status_code == 429:
                self.limiter.pause(self.api_key, _retry_after(response))
                last = _error(response)
                continue
            if response.status_code >= 500:
                last = _error(response)
                if found := await self._reconcile(awb, matcher, payload):
                    return WriteResult(action, key, "reconciled", attempt + 1, None, found)
                if attempt + 1 < self.max_attempts:
                    await self._backoff(attempt)
                continue
            if response.status_code >= 400:
                raise _error(response)
            body = _body(response)
            if body is None:
                # 2xx with nothing we can read: the write may have landed, so
                # look before saying anything - the same rule as a 5xx
                if found := await self._reconcile(awb, matcher, payload):
                    return WriteResult(action, key, "reconciled", attempt + 1, None, found)
                last = TmsError(
                    response.status_code,
                    "BAD_RESPONSE",
                    f"write {action} returned no readable body",
                )
                if attempt + 1 < self.max_attempts:
                    await self._backoff(attempt)
                continue
            return WriteResult(action, key, "applied", attempt + 1, body, None)

        raise (
            last
            if isinstance(last, TmsError)
            else TmsError(0, "RETRIES_EXHAUSTED", f"write {action} failed")
        )

    async def reattempt(
        self, awb: str, date: str, slot: str, note: str = "", *, replace: bool = False
    ) -> WriteResult:
        """FR-4.2 schedule a re-attempt.

        FR-2.6 reads the shipment first. The TMS overwrites an existing
        re-attempt without complaint and appends a second REATTEMPT_SCHEDULED,
        so this guard is the only thing standing between a changed slot and a
        double-booked courier.

        A different slot already on the shipment is a conflict by default.
        Pass replace=True when the customer is deliberately moving a booking
        that this conversation made itself.
        """
        payload = {"date": date, "slot": slot, "note": note}
        wanted = {"date": date, "slot": slot}

        # The read, the check and the write are one critical section: without
        # it two turns for the same parcel both see an empty next_attempt and
        # both book. The first one in wins, the second sees its booking.
        async with self._lock_for(awb):
            existing = (await self.get_shipment(awb)).get("next_attempt")

            if existing == wanted:
                key = idempotency_key(self.api_key, awb, "reattempt", payload)
                return WriteResult("reattempt", key, "reconciled", 0, None, existing)
            if existing and not replace:
                key = idempotency_key(self.api_key, awb, "reattempt", payload)
                return WriteResult("reattempt", key, "conflict", 0, None, existing)

            # When replacing, fold the superseded booking into the key material.
            # Without it, moving the slot A to B and back to A would regenerate
            # the first write's key, and the TMS would replay its cached 200
            # instead of applying the move back.
            key_payload = {**payload, "supersedes": existing} if existing else payload
            return await self._write(
                awb,
                "reattempt",
                "reattempt",
                payload,
                matches_reattempt,
                key_payload=key_payload,
            )

    async def update_address(
        self, awb: str, line1: str, landmark: str, city: str, pincode: str
    ) -> WriteResult:
        """FR-4.2 correct the address. The caller checks the pincode first (FR-3.4)."""
        payload = {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode}
        return await self._write(awb, "address_update", "address", payload, matches_address)

    async def switch_to_prepaid(self, awb: str) -> WriteResult:
        """FR-4.2 switch COD to prepaid. The TMS sends the payment link."""
        return await self._write(
            awb, "prepaid", "payment-mode", {"mode": "prepaid"}, matches_prepaid
        )

    async def confirm_rto(self, awb: str, reason: str) -> WriteResult:
        """FR-4.2 confirm the return to origin."""
        return await self._write(awb, "rto", "rto", {"reason": reason}, matches_rto)

    async def opt_out(self, awb: str) -> WriteResult:
        """FR-4.2 record the opt-out. Never message this shipment again."""
        return await self._write(awb, "opt_out", "opt-out", {}, matches_opt_out)

    async def aclose(self) -> None:
        await self._http.aclose()
