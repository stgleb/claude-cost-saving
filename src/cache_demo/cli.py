"""Command-line entry point: `uv run --env-file .env cache-demo` (or `python -m cache_demo`)."""

from __future__ import annotations

import argparse
import os
import sys
import textwrap
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import anthropic

from cache_demo.cache_modes import CacheMode
from cache_demo.config import (
    DEFAULT_CACHE_TTL,
    DEFAULT_CHUNK_SIZE,
    DEFAULT_DATA_DIR,
    DEFAULT_EFFORT,
    DEFAULT_ITERATIONS,
    DEFAULT_MODEL,
    DEFAULT_REPLY_LIMIT,
    DEFAULT_SOURCE_PATH,
    VALID_EFFORTS,
    Config,
    ConfigError,
    load_config,
)
from cache_demo.pricing import PRICING
from cache_demo.recorder import ExperimentRecorder
from cache_demo.runner import REQUEST_SETTINGS, RunOutcome, run_experiment

EXIT_CONFIG_ERROR = 2
EXIT_CODES = {"completed": 0, "stopped": 1, "failed": 1, "interrupted": 130}

ENVIRONMENT_HELP = f"""\
environment variables:
  ANTHROPIC_API_KEY  required: your Claude API key
  CLAUDE_MODEL       model id with a price row in pricing.py (default: {DEFAULT_MODEL})
  CLAUDE_EFFORT      {" | ".join(VALID_EFFORTS)} (default: {DEFAULT_EFFORT})
  CACHE_TTL          cache pattern (default: {DEFAULT_CACHE_TTL}):
                       none  no cache_control markers
                       5m    5-minute cache on the newest message
                       1h    1-hour cache on the newest message
                       miss  1-hour cache, but the first token of the prompt changes
                             every iteration, so every request misses the cache
  CHUNK_SIZE         characters of the book added per iteration (default: {DEFAULT_CHUNK_SIZE})
  ITERATIONS         requests in the conversation (default: {DEFAULT_ITERATIONS})
  REPLY_LIMIT        reply length the system prompt asks for (default: {DEFAULT_REPLY_LIMIT}):
                       bounded    one sentence of at most 25 words
                       unbounded  a summary, with no length limit

Reads {DEFAULT_SOURCE_PATH} and writes {DEFAULT_DATA_DIR}/<experiment>.json in the current
directory, so run it from the repository root. Every run calls the API and costs money.

exit codes: 0 completed, 1 stopped (refusal or empty reply) or failed (API error),
2 configuration error, 130 interrupted (Ctrl-C)
"""


def _anthropic_client(api_key: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=api_key)


def main(
    argv: Sequence[str] | None = None,
    *,
    make_client: Callable[[str], Any] = _anthropic_client,
) -> int:
    parser = argparse.ArgumentParser(
        prog="cache-demo",
        description=(
            "Send Alice in Wonderland to Claude one chunk at a time in a single growing "
            "conversation, and record the token usage and cost of every request under one "
            "prompt-caching pattern. All settings come from environment variables."
        ),
        epilog=ENVIRONMENT_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.parse_args(argv)

    try:
        config = load_config(os.environ, PRICING.keys())
    except ConfigError as error:
        problems = "\n".join(f"  {line}" for line in str(error).splitlines())
        _error(f"configuration error:\n{problems}")
        return EXIT_CONFIG_ERROR
    if not config.source_path.is_file():
        _error(f"{config.source_path} not found in {Path.cwd()}: run it from the repository root.")
        return EXIT_CONFIG_ERROR

    client = make_client(config.api_key)
    recorder = ExperimentRecorder.start(config, request_settings=REQUEST_SETTINGS)
    print(format_header(config, recorder.path), flush=True)
    outcome = run_experiment(
        config,
        client,
        recorder,
        on_iteration=lambda entry: print(format_iteration(entry, config.iterations), flush=True),
    )
    print(format_summary(outcome, recorder.summary, config.iterations, recorder.path))
    return EXIT_CODES[outcome.status]


def format_iteration(entry: Mapping[str, Any], total: int) -> str:
    """One console line per iteration (plus one line per note), from the saved entry."""
    usage = entry["usage"]
    session = entry["session_totals"]["cost_usd"]
    line = " | ".join(
        [
            f"{entry['iteration']:>{len(str(total))}}/{total}",
            f"prompt {usage['prompt_tokens']:,}",
            f"uncached {usage['input_tokens']:,}",
            f"write {usage['cache_write_tokens']:,}",
            f"read {usage['cache_read_tokens']:,}",
            f"out {usage['output_tokens']:,}",
            f"${entry['cost_usd']['total']:.4f}",
            f"session ${session['total']:.4f}",
            f"saved {_percent(session['saved_vs_no_cache'], session['no_cache_baseline'])}%",
        ]
    )
    return "\n".join([line, *(f"    note: {note}" for note in entry.get("notes", []))])


def format_summary(
    outcome: RunOutcome, summary: Mapping[str, Any], total: int, path: Path
) -> str:
    tokens = summary["tokens"]
    cost = summary["cost_usd"]
    head = f"{outcome.status}: {summary['iterations_completed']}/{total} iterations"
    if outcome.reason:
        head += f" ({outcome.reason})"
    return "\n".join(
        [
            head,
            f"  prompt tokens {tokens['prompt_tokens']:,} = read {tokens['cache_read_tokens']:,}"
            f" + written {tokens['cache_write_tokens']:,} + uncached {tokens['input_tokens']:,};"
            f" output tokens {tokens['output_tokens']:,}",
            f"  cost ${cost['total']:.4f} vs ${cost['no_cache_baseline']:.4f} without caching"
            f" (saved {_percent(cost['saved_vs_no_cache'], cost['no_cache_baseline'])}%)",
            f"  cache hit ratio {summary['cache_hit_ratio']:.0%}",
            f"  results: {path}",
        ]
    )


def _percent(part: float, whole: float) -> int:
    # round() returns an int, so a float-noise result prints as "0", never "-0".
    return round(100 * part / whole) if whole else 0


def format_header(config: Config, path: Path) -> str:
    """The settings, what the cache mode does, and where the run is saved."""
    settings = (
        f"cache-demo: {config.model} | effort {config.effort} | cache_ttl {config.cache_ttl}"
        f" | reply {config.reply_limit} | chunk {config.chunk_size:,} chars"
        f" | {config.iterations} iterations"
    )
    explanation = textwrap.fill(
        CacheMode(config.cache_ttl).explanation,
        width=96,
        initial_indent="  ",
        subsequent_indent="  ",
    )
    return f"{settings}\n{explanation}\n  saving to {path}"


def _error(message: str) -> None:
    print(f"cache-demo: {message}", file=sys.stderr)
