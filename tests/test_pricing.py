import httpx
import pytest

from app.pricing import DEFAULT_USD, Pricing

CATALOGUE = {
    "openai": {
        "api": "https://api.openai.com/v1",
        "models": {"gpt-4o-mini": {"cost": {"input": 0.15, "output": 0.60}}},
    },
    "deepseek": {
        "api": "https://api.deepseek.com",
        "models": {"deepseek-chat": {"cost": {"input": 0.27, "output": 1.10}}},
    },
    "reseller": {
        "api": "https://reseller.example/v1",
        # the same model, priced differently by a different provider
        "models": {"gpt-4o-mini": {"cost": {"input": 2.00, "output": 3.00}}},
    },
}


def mock_http(routes: dict[str, httpx.Response]) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        for fragment, response in routes.items():
            if fragment in str(request.url):
                return response
        return httpx.Response(404, json={"status": 404, "message": "not found"})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def pricing() -> Pricing:
    return Pricing(catalogue=CATALOGUE, usd_inr=90.0)


def test_cost_uses_the_provider_the_base_url_points_at():
    # FR-5.6 the same model costs what the provider being called charges
    p = pricing()

    direct = p.cost_inr("gpt-4o-mini", 1_000_000, 0, base_url="https://api.openai.com/v1")
    resold = p.cost_inr("gpt-4o-mini", 1_000_000, 0, base_url="https://reseller.example/v1")

    assert direct == pytest.approx(13.5)  # 0.15 USD * 90
    assert resold == pytest.approx(180.0)  # 2.00 USD * 90


def test_an_unknown_host_falls_back_to_any_provider_that_lists_the_model():
    assert pricing().cost_inr("gpt-4o-mini", 1_000_000, 0, base_url="https://who.example") > 0


def test_cost_converts_usd_to_inr():
    cost = pricing().cost_inr("deepseek-chat", 0, 1_000_000, base_url="https://api.deepseek.com")
    assert cost == pytest.approx(99.0)  # 1.10 USD * 90


def test_an_unknown_model_uses_the_default_rate():
    assert pricing().rate_for("a-model-nobody-has-priced") == DEFAULT_USD


def test_a_model_with_no_cost_in_the_catalogue_is_skipped():
    catalogue = {"openai": {"models": {"mystery": {"id": "mystery"}}}}
    assert Pricing(catalogue=catalogue, usd_inr=90.0).rate_for("mystery") == DEFAULT_USD


def test_a_provider_base_url_is_learned_from_the_catalogue():
    # the catalogue carries an `api` base URL for most providers
    assert pricing().rate_for("deepseek-chat", "https://api.deepseek.com") == (0.27, 1.10)


@pytest.mark.anyio
async def test_catalogue_and_fx_are_fetched_once():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if "models.dev" in str(request.url):
            return httpx.Response(200, json=CATALOGUE)
        # Frankfurter v2: a flat list of rows, not v1's nested map
        return httpx.Response(
            200,
            json=[
                {"date": "2026-12-26", "base": "USD", "quote": "USD", "rate": 1},
                {"date": "2026-12-26", "base": "USD", "quote": "INR", "rate": 92.89},
            ],
        )

    p = Pricing(http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    await p.ensure_loaded()
    await p.ensure_loaded()

    assert p.usd_inr == pytest.approx(92.89)
    assert len(calls) == 2, "the catalogue and the fx rate are fetched once per process"
    assert p.cost_inr("gpt-4o-mini", 1_000_000, 0, base_url="https://api.openai.com/v1") == (
        pytest.approx(0.15 * 92.89)
    )


@pytest.mark.anyio
async def test_an_unreachable_catalogue_does_not_raise_and_does_not_zero_the_cost():
    # NFR-1 cost is a metric, not a control: the app must still run
    broken = mock_http({})
    p = Pricing(http=broken)
    await p.ensure_loaded()

    assert p.loaded is True
    assert p.cost_inr("gpt-4o-mini", 1_000_000, 0) > 0
