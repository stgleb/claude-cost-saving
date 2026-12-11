"""Experiment settings, read from environment variables and validated up front.

Every problem is collected and reported in one ConfigError, so a misconfigured run
fails before it makes a single (paid) API call.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path

VALID_EFFORTS = ("low", "medium", "high", "xhigh", "max")
VALID_CACHE_TTLS = ("5m", "1h", "none", "miss")
VALID_REPLY_LIMITS = ("bounded", "unbounded")

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_EFFORT = "low"
DEFAULT_CACHE_TTL = "5m"
DEFAULT_CHUNK_SIZE = 1024
DEFAULT_ITERATIONS = 10
DEFAULT_REPLY_LIMIT = "bounded"
DEFAULT_SOURCE_PATH = Path("alice_in_wonderland.txt")
DEFAULT_DATA_DIR = Path("data")


class ConfigError(ValueError):
    """Invalid or missing settings; the message lists every problem, one per line."""


@dataclass(frozen=True)
class Config:
    api_key: str = field(repr=False)
    model: str = DEFAULT_MODEL
    effort: str = DEFAULT_EFFORT
    cache_ttl: str = DEFAULT_CACHE_TTL
    chunk_size: int = DEFAULT_CHUNK_SIZE
    iterations: int = DEFAULT_ITERATIONS
    reply_limit: str = DEFAULT_REPLY_LIMIT
    source_path: Path = DEFAULT_SOURCE_PATH
    data_dir: Path = DEFAULT_DATA_DIR


def load_config(environ: Mapping[str, str], known_models: Collection[str]) -> Config:
    """Build a Config from environment variables.

    `known_models` are the model ids that have a price row; any other model is
    rejected because the run's cost could not be computed.
    """
    errors: list[str] = []

    def setting(name: str) -> str:
        # Blank values count as unset, so "CACHE_TTL=" in .env means "use the default".
        return environ.get(name, "").strip()

    api_key = setting("ANTHROPIC_API_KEY")
    if not api_key:
        errors.append(
            "ANTHROPIC_API_KEY is not set: put your key in .env (see .env.example) or export it. "
            "A value set in your shell, even an empty one, takes precedence over .env."
        )

    model = setting("CLAUDE_MODEL") or DEFAULT_MODEL
    if model not in known_models:
        errors.append(
            f"CLAUDE_MODEL={model!r} has no price row, so its cost can't be computed. "
            f"Known models: {', '.join(sorted(known_models))} "
            "(add a row to src/cache_demo/pricing.py to use another model)."
        )

    effort = setting("CLAUDE_EFFORT").lower() or DEFAULT_EFFORT
    if effort not in VALID_EFFORTS:
        errors.append(f"CLAUDE_EFFORT={effort!r} must be one of: {', '.join(VALID_EFFORTS)}.")

    cache_ttl = setting("CACHE_TTL").lower() or DEFAULT_CACHE_TTL
    if cache_ttl not in VALID_CACHE_TTLS:
        errors.append(f"CACHE_TTL={cache_ttl!r} must be one of: {', '.join(VALID_CACHE_TTLS)}.")

    chunk_size = _positive_int(setting("CHUNK_SIZE"), "CHUNK_SIZE", DEFAULT_CHUNK_SIZE, errors)
    iterations = _positive_int(setting("ITERATIONS"), "ITERATIONS", DEFAULT_ITERATIONS, errors)

    reply_limit = setting("REPLY_LIMIT").lower() or DEFAULT_REPLY_LIMIT
    if reply_limit not in VALID_REPLY_LIMITS:
        errors.append(
            f"REPLY_LIMIT={reply_limit!r} must be one of: {', '.join(VALID_REPLY_LIMITS)}."
        )

    if errors:
        raise ConfigError("\n".join(errors))

    return Config(
        api_key=api_key,
        model=model,
        effort=effort,
        cache_ttl=cache_ttl,
        chunk_size=chunk_size,
        iterations=iterations,
        reply_limit=reply_limit,
    )


def _positive_int(raw: str, name: str, default: int, errors: list[str]) -> int:
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        errors.append(f"{name}={raw!r} must be a whole number >= 1.")
        return default
    return value
