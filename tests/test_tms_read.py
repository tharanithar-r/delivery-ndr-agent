import httpx
import pytest

from app.tms import RateLimiter, TmsClient, TmsError


class FakeClock:
    """Stand-in for time.monotonic + asyncio.sleep, so no test ever sleeps."""

    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.t += seconds


def make_client(handler, clock=None, **kwargs) -> TmsClient:
    clock = clock or FakeClock()
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://tms.test",
    )
    return TmsClient(
        "test-key",
        base_url="https://tms.test",
        http=http,
        limiter=RateLimiter(30, clock=clock, sleep=clock.sleep),
        sleep=clock.sleep,
        rng=lambda: 0.0,
        **kwargs,
    )


def ndr_page(page: int, next_page):
    body = {"data": [{"awb": f"AWB{page}"}], "page": page, "per_page": 50, "total": 2}
    if next_page is not None:
        body["next_page"] = next_page
    return body


@pytest.mark.anyio
async def test_500_is_retried_then_succeeds():
    # FR-2.1
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) < 3:
            return httpx.Response(500, json={"error": {"code": "INTERNAL"}})
        return httpx.Response(200, json={"data": [{"awb": "A1"}], "total": 1})

    client = make_client(handler)
    assert await client.get_ndr("A1") == {"awb": "A1"}
    assert len(calls) == 3


@pytest.mark.anyio
async def test_retries_stop_after_max_attempts():
    # FR-2.1
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503, json={"error": {"code": "UNAVAILABLE"}})

    client = make_client(handler, max_attempts=3)
    with pytest.raises(TmsError) as caught:
        await client.get_ndr("A1")
    assert caught.value.status == 503
    assert len(calls) == 3


@pytest.mark.anyio
async def test_backoff_grows_between_retries():
    # FR-2.1
    clock = FakeClock()
    slept = []

    async def handler(request):
        return httpx.Response(500, json={})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://tms.test")
    client = TmsClient(
        "test-key",
        http=http,
        limiter=RateLimiter(1_000_000, clock=clock, sleep=clock.sleep),
        sleep=lambda s: slept.append(s) or clock.sleep(s),
        backoff_base=1.0,
        rng=lambda: 1.0,
        max_attempts=3,
    )
    with pytest.raises(TmsError):
        await client.get_ndr("A1")

    # rng() is pinned to 1.0 so the jitter ceiling is the whole delay: 1, 2.
    assert slept == [1.0, 2.0]


@pytest.mark.anyio
async def test_429_honours_retry_after_and_retries():
    # FR-2.2
    clock = FakeClock()
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "5"}, json={})
        return httpx.Response(200, json={"data": [{"awb": "A1"}], "total": 1})

    client = make_client(handler, clock)
    assert await client.get_ndr("A1") == {"awb": "A1"}
    assert len(calls) == 2
    assert clock.t >= 5.0


@pytest.mark.anyio
async def test_client_error_is_not_retried():
    # FR-2.1 only 5xx, 429 and transport errors are retried
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            404, json={"error": {"code": "NOT_FOUND", "message": "No such shipment"}}
        )

    client = make_client(handler)
    with pytest.raises(TmsError) as caught:
        await client.get_ndr("NOPE")
    assert caught.value.status == 404
    assert caught.value.code == "NOT_FOUND"
    assert len(calls) == 1


@pytest.mark.anyio
async def test_rate_limiter_spaces_requests_per_key():
    # FR-2.2 30 per minute is one every 2 seconds
    clock = FakeClock()
    limiter = RateLimiter(30, clock=clock, sleep=clock.sleep)

    for _ in range(3):
        await limiter.acquire("key-a")
    assert clock.t == pytest.approx(4.0)

    await limiter.acquire("key-b")
    assert clock.t == pytest.approx(4.0), "a different key must not wait on key-a"


@pytest.mark.anyio
async def test_pause_holds_every_caller_on_that_key():
    # FR-2.2 a 429 pauses the whole bucket
    clock = FakeClock()
    limiter = RateLimiter(30, clock=clock, sleep=clock.sleep)

    await limiter.acquire("key-a")
    limiter.pause("key-a", 10.0)
    await limiter.acquire("key-a")
    assert clock.t >= 10.0


@pytest.mark.anyio
async def test_list_ndr_walks_next_page_until_null():
    # FR-2.3
    seen = []

    def handler(request):
        page = int(request.url.params["page"])
        seen.append(page)
        return httpx.Response(200, json=ndr_page(page, next_page=2 if page == 1 else None))

    client = make_client(handler)
    awbs = [event["awb"] async for event in client.list_ndr()]
    assert awbs == ["AWB1", "AWB2"]
    assert seen == [1, 2]


@pytest.mark.anyio
async def test_list_ndr_stops_when_next_page_is_absent():
    # FR-2.3 handle an absent key as well as an explicit null
    client = make_client(lambda request: httpx.Response(200, json=ndr_page(1, next_page=None)))
    awbs = [event["awb"] async for event in client.list_ndr()]
    assert awbs == ["AWB1"]


@pytest.mark.anyio
async def test_get_ndr_returns_none_when_there_is_no_event():
    # FR-2.3 the TMS answers 200 with an empty list for an unknown AWB
    client = make_client(
        lambda request: httpx.Response(200, json={"data": [], "total": 0, "next_page": None})
    )
    assert await client.get_ndr("NOPE") is None


@pytest.mark.anyio
async def test_requests_carry_the_bearer_token():
    seen = []

    def handler(request):
        seen.append(request.headers["authorization"])
        return httpx.Response(200, json={"data": [], "total": 0, "next_page": None})

    client = make_client(handler)
    await client.get_ndr("A1")
    assert seen == ["Bearer test-key"]
