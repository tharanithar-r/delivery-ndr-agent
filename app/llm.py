"""OpenAI-compatible LLM adapter.

NFR-10 one wire protocol for every provider, no provider-native SDK.
FR-5.6 token usage and cost, so a price per rescued shipment is measurable.
"""

from __future__ import annotations

import asyncio
import os
import random
from dataclasses import dataclass
from typing import Any

import httpx

from .pricing import Pricing


class LlmError(Exception):
    def __init__(self, status: int, message: str = "") -> None:
        super().__init__(f"LLM {status}: {message}".rstrip(": "))
        self.status = status
        self.message = message


@dataclass(frozen=True)
class LlmResult:
    text: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    cost_inr: float


class LlmClient:
    """One adapter for every OpenAI-compatible endpoint.

    OpenAI, DeepSeek, Groq, Together, OpenRouter, Ollama, and Gemini through
    its /v1beta/openai surface all speak the same request and response shape,
    so the provider is an environment variable and never a code change.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        http: httpx.AsyncClient | None = None,
        pricing: Pricing | None = None,
        max_attempts: int = 5,
        backoff_base: float = 1.5,
        timeout: float = 30.0,
        sleep=asyncio.sleep,
        rng=random.random,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.pricing = pricing or Pricing()
        self._http = http or httpx.AsyncClient(timeout=timeout)
        self.max_attempts = max_attempts
        self.backoff_base = backoff_base
        self._sleep = sleep
        self._rng = rng

    @classmethod
    def from_env(cls, **kwargs: Any) -> LlmClient:
        base_url = os.environ.get("LLM_BASE_URL", "").strip()
        api_key = os.environ.get("LLM_API_KEY", "").strip()
        model = os.environ.get("LLM_MODEL", "").strip()
        if not (base_url and api_key and model):
            raise ValueError("LLM_BASE_URL, LLM_API_KEY and LLM_MODEL must all be set")
        return cls(base_url, api_key, model, **kwargs)

    async def _backoff(self, attempt: int) -> None:
        await self._sleep(self._rng() * self.backoff_base * 2**attempt)

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        temperature: float = 0.0,
        max_tokens: int | None = None,
    ) -> LlmResult:
        """One chat completion. Retries 5xx, 429 and transport errors."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens

        last: Exception | None = None
        for attempt in range(self.max_attempts):
            try:
                response = await self._http.post(
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
            except httpx.TransportError as exc:
                last = exc
                if attempt + 1 < self.max_attempts:
                    await self._backoff(attempt)
                continue

            if response.status_code == 429 or response.status_code >= 500:
                last = LlmError(response.status_code, response.text[:200])
                if attempt + 1 < self.max_attempts:
                    await self._backoff(attempt)
                continue
            if response.status_code >= 400:
                raise LlmError(response.status_code, response.text[:200])

            body = response.json()
            choice = (body.get("choices") or [{}])[0]
            usage = body.get("usage") or {}
            prompt_tokens = int(usage.get("prompt_tokens") or 0)
            completion_tokens = int(usage.get("completion_tokens") or 0)
            await self.pricing.ensure_loaded()
            return LlmResult(
                text=(choice.get("message") or {}).get("content") or "",
                model=body.get("model") or self.model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_inr=self.pricing.cost_inr(
                    self.model,
                    prompt_tokens,
                    completion_tokens,
                    base_url=self.base_url,
                ),
            )

        raise last or LlmError(0, "retries exhausted")

    async def aclose(self) -> None:
        await self._http.aclose()
