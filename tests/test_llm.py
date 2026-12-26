import json

import httpx
import pytest
from conftest import FakeClock

from app.llm import LlmClient, LlmError
from app.pricing import Pricing


def completion(text: str = "hello", prompt_tokens: int = 100, completion_tokens: int = 20) -> dict:
    return {
        "model": "gpt-4o-mini",
        "choices": [{"message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
    }


def make_llm(handler, clock=None, model: str = "gpt-4o-mini", **kwargs) -> LlmClient:
    clock = clock or FakeClock()
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return LlmClient(
        "https://llm.test/v1",
        "test-key",
        model,
        http=http,
        pricing=Pricing(catalogue={}, usd_inr=90.0),
        sleep=clock.sleep,
        rng=lambda: 0.0,
        **kwargs,
    )


@pytest.mark.anyio
async def test_complete_returns_text_and_usage():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json=completion())

    result = await make_llm(handler).complete([{"role": "user", "content": "hi"}])

    assert result.text == "hello"
    assert result.prompt_tokens == 100
    assert result.completion_tokens == 20
    assert seen["url"] == "https://llm.test/v1/chat/completions"
    assert seen["auth"] == "Bearer test-key"


@pytest.mark.anyio
async def test_a_500_is_retried_then_succeeds():
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(503, json={"error": "overloaded"})
        return httpx.Response(200, json=completion())

    result = await make_llm(handler).complete([{"role": "user", "content": "hi"}])

    assert result.text == "hello"
    assert len(calls) == 2


@pytest.mark.anyio
async def test_a_429_is_retried():
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, json={"error": "slow down"})
        return httpx.Response(200, json=completion())

    result = await make_llm(handler).complete([{"role": "user", "content": "hi"}])

    assert result.text == "hello"
    assert len(calls) == 2


@pytest.mark.anyio
async def test_a_client_error_is_raised_and_not_retried():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(401, json={"error": "bad key"})

    with pytest.raises(LlmError) as caught:
        await make_llm(handler).complete([{"role": "user", "content": "hi"}])

    assert caught.value.status == 401
    assert len(calls) == 1


@pytest.mark.anyio
async def test_json_mode_asks_the_provider_for_json():
    captured = {}

    def handler(request):
        captured.update(json.loads(request.content))
        return httpx.Response(200, json=completion())

    await make_llm(handler).complete([{"role": "user", "content": "hi"}], json_mode=True)

    assert captured["response_format"] == {"type": "json_object"}


def test_from_env_reads_the_three_variables(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.test/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "deepseek-chat")

    llm = LlmClient.from_env()

    assert llm.base_url == "https://llm.test/v1"
    assert llm.api_key == "k"
    assert llm.model == "deepseek-chat"


def test_from_env_refuses_to_start_half_configured(monkeypatch):
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(ValueError):
        LlmClient.from_env()


@pytest.mark.anyio
async def test_an_exhausted_daily_quota_is_not_retried():
    # a 429 that says "retry in 18h" is not something a backoff can fix
    calls = []
    body = [
        {
            "error": {
                "code": 429,
                "message": "You exceeded your current quota",
                "status": "RESOURCE_EXHAUSTED",
                "details": [{"retryDelay": "18h52m1.247624257s"}],
            }
        }
    ]

    def handler(request):
        calls.append(request)
        return httpx.Response(429, json=body)

    with pytest.raises(LlmError) as caught:
        await make_llm(handler).complete([{"role": "user", "content": "hi"}])

    assert caught.value.status == 429
    assert len(calls) == 1, "a daily quota must fail fast, not burn five backoffs"


@pytest.mark.anyio
async def test_a_short_429_is_still_retried():
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "1"}, json={})
        return httpx.Response(200, json=completion())

    result = await make_llm(handler).complete([{"role": "user", "content": "hi"}])

    assert result.text == "hello"
    assert len(calls) == 2


@pytest.mark.anyio
async def test_extra_body_is_merged_into_the_request():
    # deepseek-flash thinks by default; {"thinking": {"type": "disabled"}} turns it off
    captured = {}

    def handler(request):
        captured.update(json.loads(request.content))
        return httpx.Response(200, json=completion())

    llm = make_llm(handler, extra_body={"thinking": {"type": "disabled"}})
    await llm.complete([{"role": "user", "content": "hi"}])

    assert captured["thinking"] == {"type": "disabled"}


def test_from_env_reads_extra_body(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "deepseek-flash")
    monkeypatch.setenv("LLM_EXTRA_BODY", '{"thinking": {"type": "disabled"}}')

    llm = LlmClient.from_env()

    assert llm.extra_body == {"thinking": {"type": "disabled"}}


def test_from_env_rejects_an_extra_body_that_is_not_an_object(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "deepseek-flash")
    monkeypatch.setenv("LLM_EXTRA_BODY", "[1, 2, 3]")

    with pytest.raises(ValueError):
        LlmClient.from_env()
