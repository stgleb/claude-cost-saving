"""Model prices and per-request cost calculation.

Prices are USD per million tokens, copied from the pricing page on PRICING_AS_OF.
Every experiment file stores the row it was priced with, so old results stay
interpretable after prices change. Update the table from PRICING_SOURCE when
adding a model.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any

PRICING_SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing"
PRICING_AS_OF = "2026-12-11"
PER_MILLION = 1_000_000


@dataclass(frozen=True)
class Rates:
    """USD per million tokens for each billed token category."""

    input: float
    cache_write_5m: float
    cache_write_1h: float
    cache_read: float
    output: float


@dataclass(frozen=True)
class ModelPricing:
    rates: Rates
    # Shorter prompts are never cached, even with a cache_control marker.
    min_cacheable_tokens: int
    # Claude Haiku 5.5 bills a whole request at higher rates once its prompt
    # (uncached input + cache writes + cache reads) exceeds this many tokens.
    long_prompt_threshold: int | None = None
    long_prompt_rates: Rates | None = None

    def rates_for(self, prompt_tokens: int) -> Rates:
        if (
            self.long_prompt_threshold is not None
            and self.long_prompt_rates is not None
            and prompt_tokens > self.long_prompt_threshold
        ):
            return self.long_prompt_rates
        return self.rates


_FABLE_5_2 = Rates(input=8, cache_write_5m=10, cache_write_1h=16, cache_read=0.20, output=40)
_FABLE_5_1 = Rates(input=10, cache_write_5m=12.5, cache_write_1h=20, cache_read=0.25, output=50)
_FABLE_5 = Rates(input=10, cache_write_5m=12.5, cache_write_1h=20, cache_read=1.0, output=50)
_OPUS_4X_5 = Rates(input=5, cache_write_5m=6.25, cache_write_1h=10, cache_read=0.50, output=25)

# Only models that accept adaptive thinking + effort, which every request sends.
# (Claude Haiku 4.5 and Claude Opus 4.5 need budget_tokens instead, so they are left out.)
PRICING: dict[str, ModelPricing] = {
    "claude-fable-5-2": ModelPricing(_FABLE_5_2, min_cacheable_tokens=512),
    "claude-mythos-5-2": ModelPricing(_FABLE_5_2, min_cacheable_tokens=512),
    "claude-fable-5-1": ModelPricing(_FABLE_5_1, min_cacheable_tokens=512),
    "claude-mythos-5-1": ModelPricing(_FABLE_5_1, min_cacheable_tokens=512),
    "claude-fable-5": ModelPricing(_FABLE_5, min_cacheable_tokens=512),
    "claude-mythos-5": ModelPricing(_FABLE_5, min_cacheable_tokens=512),
    "claude-opus-5-5": ModelPricing(
        Rates(input=4, cache_write_5m=5, cache_write_1h=8, cache_read=0.20, output=20),
        min_cacheable_tokens=512,
    ),
    "claude-opus-5": ModelPricing(_OPUS_4X_5, min_cacheable_tokens=512),
    "claude-opus-4-8": ModelPricing(_OPUS_4X_5, min_cacheable_tokens=1024),
    "claude-opus-4-7": ModelPricing(_OPUS_4X_5, min_cacheable_tokens=2048),
    "claude-opus-4-6": ModelPricing(_OPUS_4X_5, min_cacheable_tokens=4096),
    "claude-sonnet-5-5": ModelPricing(
        Rates(input=2, cache_write_5m=2.5, cache_write_1h=4, cache_read=0.10, output=10),
        min_cacheable_tokens=512,
    ),
    "claude-sonnet-5": ModelPricing(
        Rates(input=2, cache_write_5m=2.5, cache_write_1h=4, cache_read=0.20, output=10),
        min_cacheable_tokens=1024,
    ),
    "claude-sonnet-4-6": ModelPricing(
        Rates(input=3, cache_write_5m=3.75, cache_write_1h=6, cache_read=0.30, output=15),
        min_cacheable_tokens=1024,
    ),
    "claude-haiku-5-5": ModelPricing(
        Rates(input=0.10, cache_write_5m=0.125, cache_write_1h=0.20, cache_read=0.01, output=0.50),
        min_cacheable_tokens=512,
        long_prompt_threshold=100_000,
        long_prompt_rates=Rates(
            input=0.50, cache_write_5m=0.625, cache_write_1h=1.0, cache_read=0.05, output=2.50
        ),
    ),
}


@dataclass(frozen=True)
class TokenUsage:
    """Token counts of one request (or a sum of requests), split by billing category."""

    input_tokens: int = 0  # uncached input: tokens after the last cache breakpoint
    cache_write_5m_tokens: int = 0
    cache_write_1h_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0  # includes thinking tokens

    @classmethod
    def from_api(cls, usage: Any, write_ttl: str | None) -> TokenUsage:
        """Normalize an SDK `Usage` object.

        `write_ttl` ("5m" or "1h") is the TTL the request asked for; it is used only
        when the response has no per-TTL breakdown of its cache writes.
        """
        written = usage.cache_creation_input_tokens or 0
        breakdown = usage.cache_creation
        if breakdown is not None:
            write_5m = breakdown.ephemeral_5m_input_tokens or 0
            write_1h = breakdown.ephemeral_1h_input_tokens or 0
        elif write_ttl == "1h":
            write_5m, write_1h = 0, written
        else:
            write_5m, write_1h = written, 0
        return cls(
            input_tokens=usage.input_tokens or 0,
            cache_write_5m_tokens=write_5m,
            cache_write_1h_tokens=write_1h,
            cache_read_tokens=usage.cache_read_input_tokens or 0,
            output_tokens=usage.output_tokens or 0,
        )

    @property
    def cache_write_tokens(self) -> int:
        return self.cache_write_5m_tokens + self.cache_write_1h_tokens

    @property
    def prompt_tokens(self) -> int:
        """Everything the model read: uncached input + cache writes + cache reads."""
        return self.input_tokens + self.cache_write_tokens + self.cache_read_tokens

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            **{f.name: getattr(self, f.name) + getattr(other, f.name) for f in fields(self)}
        )


@dataclass(frozen=True)
class Cost:
    """USD cost of one request (or a sum of requests)."""

    input: float = 0.0
    cache_write_5m: float = 0.0
    cache_write_1h: float = 0.0
    cache_read: float = 0.0
    output: float = 0.0
    no_cache_baseline: float = 0.0  # the same tokens billed with no caching at all

    @property
    def input_side(self) -> float:
        return self.input + self.cache_write_5m + self.cache_write_1h + self.cache_read

    @property
    def total(self) -> float:
        return self.input_side + self.output

    @property
    def saved_vs_no_cache(self) -> float:
        return self.no_cache_baseline - self.total

    def __add__(self, other: Cost) -> Cost:
        return Cost(**{f.name: getattr(self, f.name) + getattr(other, f.name) for f in fields(self)})


def compute_cost(pricing: ModelPricing, usage: TokenUsage) -> Cost:
    rates = pricing.rates_for(usage.prompt_tokens)
    return Cost(
        input=usage.input_tokens * rates.input / PER_MILLION,
        cache_write_5m=usage.cache_write_5m_tokens * rates.cache_write_5m / PER_MILLION,
        cache_write_1h=usage.cache_write_1h_tokens * rates.cache_write_1h / PER_MILLION,
        cache_read=usage.cache_read_tokens * rates.cache_read / PER_MILLION,
        output=usage.output_tokens * rates.output / PER_MILLION,
        no_cache_baseline=(usage.prompt_tokens * rates.input + usage.output_tokens * rates.output)
        / PER_MILLION,
    )
