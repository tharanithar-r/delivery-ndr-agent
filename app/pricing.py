"""Model pricing from the public models.dev catalogue.

FR-5.6 a rupee cost per rescued shipment, without a hardcoded rate card.
NFR-1  an unreachable catalogue must not stop the app or zero the cost.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlparse

import httpx

log = logging.getLogger(__name__)

CATALOGUE_URL = "https://models.dev/api.json"
FX_URL = "https://api.frankfurter.dev/v2/rates?base=USD&quotes=INR"
DEFAULT_USD_INR = 88.0

# Hosts for the providers whose catalogue entry carries no `api` base URL.
HOST_PROVIDERS = {
    "api.openai.com": "openai",
    "api.groq.com": "groq",
    "api.together.xyz": "together",
    "generativelanguage.googleapis.com": "google",
    "api.anthropic.com": "anthropic",
}

# Last resort if the catalogue cannot be fetched. USD per 1M tokens.
# Deliberately non-zero: a cost of zero silently understates the number
# finance is being asked to approve.
FALLBACK_USD: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gemini-2.0-flash": (0.10, 0.40),
    "deepseek-chat": (0.27, 1.10),
}
DEFAULT_USD = (0.15, 0.60)

Rates = tuple[float, float]


def _usd_inr(response: httpx.Response) -> float:
    """Read USD/INR out of a Frankfurter v2 response.

    v2 answers with a flat list of rows, and /v2/rates also carries an
    identity row for the base currency, so pick the row by quote.
    """
    response.raise_for_status()
    for row in response.json():
        if row.get("base") == "USD" and row.get("quote") == "INR":
            return float(row["rate"])
    raise ValueError("no USD/INR row in the Frankfurter response")


class Pricing:
    """USD list prices per 1M tokens, keyed by provider then model."""

    def __init__(
        self,
        *,
        http: httpx.AsyncClient | None = None,
        usd_inr: float | None = None,
        catalogue: dict[str, Any] | None = None,
    ) -> None:
        self._http = http
        self._usd_inr = usd_inr
        self._rates: dict[str, dict[str, Rates]] = {}
        self._hosts: dict[str, str] = dict(HOST_PROVIDERS)
        self._loaded = False

        if catalogue is not None:
            self._ingest(catalogue)
            self._loaded = True

    async def ensure_loaded(self) -> None:
        """Fetch the catalogue once per process. Never raises."""
        if self._loaded:
            return
        self._loaded = True

        http = self._http or httpx.AsyncClient(timeout=20.0)
        try:
            catalogue = (await http.get(CATALOGUE_URL)).json()
            self._ingest(catalogue)
            if self._usd_inr is None:
                self._usd_inr = _usd_inr(await http.get(FX_URL))
        except Exception:
            log.warning("pricing catalogue unavailable, falling back to built-in rates")
        finally:
            if self._http is None:
                await http.aclose()

        if self._usd_inr is None:
            self._usd_inr = DEFAULT_USD_INR

    def _ingest(self, catalogue: dict[str, Any]) -> None:
        for provider_id, provider in catalogue.items():
            table: dict[str, Rates] = {}
            for model_id, model in (provider.get("models") or {}).items():
                cost = model.get("cost") or {}
                if "input" in cost and "output" in cost:
                    table[model_id] = (float(cost["input"]), float(cost["output"]))
            if table:
                self._rates[provider_id] = table
            if api := provider.get("api"):
                self._hosts[urlparse(api).netloc] = provider_id

    def _provider_for(self, base_url: str) -> str | None:
        return self._hosts.get(urlparse(base_url).netloc) if base_url else None

    def rate_for(self, model: str, base_url: str = "") -> Rates:
        """Prefer the provider the base URL points at, then any provider."""
        provider = self._provider_for(base_url)
        if provider and model in self._rates.get(provider, {}):
            return self._rates[provider][model]
        for table in self._rates.values():
            if model in table:
                return table[model]
        return FALLBACK_USD.get(model, DEFAULT_USD)

    def cost_inr(
        self,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        *,
        base_url: str = "",
    ) -> float:
        prompt_usd, completion_usd = self.rate_for(model, base_url)
        usd = (
            prompt_tokens * prompt_usd / 1_000_000 + completion_tokens * completion_usd / 1_000_000
        )
        return round(usd * (self._usd_inr or DEFAULT_USD_INR), 6)

    @property
    def usd_inr(self) -> float:
        return self._usd_inr or DEFAULT_USD_INR

    @property
    def loaded(self) -> bool:
        return self._loaded
