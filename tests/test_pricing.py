import pytest
from anthropic.types import CacheCreation, Usage

from cache_demo.config import DEFAULT_MODEL
from cache_demo.pricing import PRICING, Cost, TokenUsage, compute_cost


def test_opus_5_5_prices_each_token_category_at_its_own_rate():
    usage = TokenUsage(
        input_tokens=1_000,
        cache_write_5m_tokens=2_000,
        cache_write_1h_tokens=3_000,
        cache_read_tokens=4_000,
        output_tokens=500,
    )

    cost = compute_cost(PRICING["claude-opus-5-5"], usage)

    # $4 input, $5 5m write, $8 1h write, $0.20 cache read, $20 output per MTok
    assert cost.input == pytest.approx(0.004)
    assert cost.cache_write_5m == pytest.approx(0.010)
    assert cost.cache_write_1h == pytest.approx(0.024)
    assert cost.cache_read == pytest.approx(0.0008)
    assert cost.output == pytest.approx(0.010)
    assert cost.total == pytest.approx(0.0488)
    assert cost.input_side == pytest.approx(0.0388)
    # Same 10,000 prompt tokens + 500 output with no caching at all: $0.040 + $0.010
    assert cost.no_cache_baseline == pytest.approx(0.050)
    assert cost.saved_vs_no_cache == pytest.approx(0.0012)


def test_a_full_1h_cache_miss_costs_twice_the_uncached_input_price():
    usage = TokenUsage(cache_write_1h_tokens=10_000)

    cost = compute_cost(PRICING["claude-opus-5-5"], usage)

    assert cost.total == pytest.approx(0.080)
    assert cost.no_cache_baseline == pytest.approx(0.040)
    assert cost.saved_vs_no_cache == pytest.approx(-0.040)


def test_from_api_takes_cache_writes_from_the_per_ttl_breakdown():
    api_usage = Usage(
        input_tokens=10,
        output_tokens=7,
        cache_creation_input_tokens=400,
        cache_read_input_tokens=50,
        cache_creation=CacheCreation(ephemeral_5m_input_tokens=100, ephemeral_1h_input_tokens=300),
    )

    usage = TokenUsage.from_api(api_usage, write_ttl="5m")

    assert usage == TokenUsage(
        input_tokens=10,
        cache_write_5m_tokens=100,
        cache_write_1h_tokens=300,
        cache_read_tokens=50,
        output_tokens=7,
    )
    assert usage.cache_write_tokens == 400
    assert usage.prompt_tokens == 460


@pytest.mark.parametrize(("write_ttl", "expected_5m", "expected_1h"), [("1h", 0, 400), ("5m", 400, 0)])
def test_from_api_without_a_breakdown_charges_writes_at_the_modes_ttl(
    write_ttl, expected_5m, expected_1h
):
    api_usage = Usage(input_tokens=10, output_tokens=7, cache_creation_input_tokens=400)

    usage = TokenUsage.from_api(api_usage, write_ttl=write_ttl)

    assert (usage.cache_write_5m_tokens, usage.cache_write_1h_tokens) == (expected_5m, expected_1h)


def test_from_api_treats_absent_cache_fields_as_zero():
    usage = TokenUsage.from_api(Usage(input_tokens=12, output_tokens=3), write_ttl=None)

    assert usage == TokenUsage(input_tokens=12, output_tokens=3)


def test_haiku_5_5_bills_prompts_over_100k_tokens_at_the_long_prompt_rates():
    haiku = PRICING["claude-haiku-5-5"]

    at_threshold = compute_cost(haiku, TokenUsage(input_tokens=100_000))
    over_threshold = compute_cost(haiku, TokenUsage(input_tokens=100_001))
    # Cache reads count toward prompt length too: 1 + 100,000 = 100,001 tokens
    reads_push_it_over = compute_cost(haiku, TokenUsage(input_tokens=1, cache_read_tokens=100_000))

    assert at_threshold.total == pytest.approx(0.01)  # 100,000 x $0.10/MTok
    assert over_threshold.total == pytest.approx(0.0500005)  # 100,001 x $0.50/MTok
    assert reads_push_it_over.total == pytest.approx(0.0050005)  # $0.50 input + $0.05 read rates


def test_every_price_row_follows_the_published_cache_multipliers():
    for model, pricing in PRICING.items():
        tiers = [pricing.rates] + ([pricing.long_prompt_rates] if pricing.long_prompt_rates else [])
        for rates in tiers:
            assert rates.cache_write_5m == pytest.approx(1.25 * rates.input), model
            assert rates.cache_write_1h == pytest.approx(2 * rates.input), model
            assert 0 < rates.cache_read < rates.input, model
            assert rates.output > rates.input, model


def test_the_default_model_has_a_price_row():
    assert DEFAULT_MODEL in PRICING


def test_usage_and_cost_add_up_into_session_totals():
    first = TokenUsage(input_tokens=1, cache_write_5m_tokens=2, cache_write_1h_tokens=3,
                       cache_read_tokens=4, output_tokens=5)
    second = TokenUsage(input_tokens=10, cache_write_5m_tokens=20, cache_write_1h_tokens=30,
                        cache_read_tokens=40, output_tokens=50)

    assert first + second == TokenUsage(input_tokens=11, cache_write_5m_tokens=22,
                                        cache_write_1h_tokens=33, cache_read_tokens=44,
                                        output_tokens=55)

    total = Cost(input=0.1, cache_write_5m=0.2, cache_write_1h=0.3, cache_read=0.4, output=0.5,
                 no_cache_baseline=2.0) + Cost(input=1.0, output=1.0, no_cache_baseline=2.5)
    assert total.input == pytest.approx(1.1)
    assert total.output == pytest.approx(1.5)
    assert total.total == pytest.approx(3.5)
    assert total.no_cache_baseline == pytest.approx(4.5)
