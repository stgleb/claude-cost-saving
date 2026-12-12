"""Bounded vs unbounded replies: `uv run --env-file .env cache-demo-reply-limit`.

Runs the same conversation twice under a 1-hour cache: first with the system prompt that
limits each reply to one sentence of at most 25 words, then with the prompt that sets no
limit. Every request after the first must read everything cached before it; a miss stops
the run. Then it prints the two runs side by side.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import anthropic

from cache_demo.cli import (
    EXIT_CODES,
    EXIT_CONFIG_ERROR,
    format_header,
    format_iteration,
    format_summary,
)
from cache_demo.config import VALID_REPLY_LIMITS, ConfigError, load_config
from cache_demo.pricing import PRICING
from cache_demo.recorder import ExperimentRecorder
from cache_demo.report import format_table
from cache_demo.runner import REQUEST_SETTINGS, run_experiment

PROG = "cache-demo-reply-limit"
CACHE_TTL = "1h"
# 1,470 characters put the first request at about 650 tokens, above the 512-token minimum
# cacheable length of the 5.5 models; at the usual 1,024 it is about 480 and caches nothing.
DEFAULT_CHUNK_SIZE = 1470

HEADERS = ("variant", "status", "iters", "words/reply", "out/request", "prompt", "read", "write",
           "hit", "input $", "output $", "total $")

EPILOG = f"""\
Runs cache-demo twice with the same settings, bounded first, then prints both runs side by
side. Each run is saved to data/ like any cache-demo run. These are two paid runs.

environment variables (as for cache-demo; see cache-demo --help):
  ANTHROPIC_API_KEY  required: your Claude API key
  CLAUDE_MODEL       model id with a price row in pricing.py
  CLAUDE_EFFORT      effort for both runs
  ITERATIONS         requests in each conversation
  CHUNK_SIZE         defaults to {DEFAULT_CHUNK_SIZE} here, so the first request is long enough to
                     cache
  CACHE_TTL          ignored: always {CACHE_TTL}
  REPLY_LIMIT        ignored: bounded, then unbounded
                       bounded    one sentence of at most 25 words
                       unbounded  a summary, with no length limit

Every request from iteration 2 on must read everything the previous request read or wrote;
a miss stops the run, and the first request must write the cache. If the bounded run does not
complete, the unbounded run is skipped.

comparison columns: words/reply = average words in the reply text; out/request = average
output tokens, thinking included; the rest as in cache-demo-report.

exit codes: 0 both runs completed, 1 a run stopped (refusal, empty reply, cache miss) or
failed (API error), 2 configuration error, 130 interrupted (Ctrl-C)
"""


def _anthropic_client(api_key: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=api_key)


def main(
    argv: Sequence[str] | None = None,
    *,
    make_client: Callable[[str], Any] = _anthropic_client,
) -> int:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=(
            "Compare a reply limited by the system prompt with an unlimited one: the same "
            "conversation over Alice in Wonderland, twice, under a 1-hour cache that must hit "
            "on every request."
        ),
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.parse_args(argv)

    try:
        config = load_config(driver_environment(os.environ), PRICING.keys())
    except ConfigError as error:
        problems = "\n".join(f"  {line}" for line in str(error).splitlines())
        _error(f"configuration error:\n{problems}")
        return EXIT_CONFIG_ERROR
    if not config.source_path.is_file():
        _error(f"{config.source_path} not found in {Path.cwd()}: run it from the repository root.")
        return EXIT_CONFIG_ERROR

    client = make_client(config.api_key)
    paths: list[Path] = []
    exit_code = 0
    for reply_limit in VALID_REPLY_LIMITS:
        run_config = replace(config, reply_limit=reply_limit)
        recorder = ExperimentRecorder.start(run_config, request_settings=REQUEST_SETTINGS)
        paths.append(recorder.path)
        print(format_header(run_config, recorder.path), flush=True)
        outcome = run_experiment(
            run_config,
            client,
            recorder,
            require_cache_hits=True,
            on_iteration=lambda entry: print(
                format_iteration(entry, config.iterations), flush=True
            ),
        )
        print(format_summary(outcome, recorder.summary, config.iterations, recorder.path))
        print(flush=True)
        if outcome.status != "completed":
            exit_code = EXIT_CODES[outcome.status]
            if reply_limit == VALID_REPLY_LIMITS[0]:
                print(f"skipping the unbounded run: the bounded run {outcome.status}\n")
                break

    documents = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
    print(format_comparison(documents))
    return exit_code


def driver_environment(environ: Mapping[str, str]) -> dict[str, str]:
    """The settings for both runs: CACHE_TTL forced to 1h, no REPLY_LIMIT, and the larger
    default chunk unless CHUNK_SIZE is set."""
    settings = dict(environ)
    settings["CACHE_TTL"] = CACHE_TTL
    settings.pop("REPLY_LIMIT", None)
    if not settings.get("CHUNK_SIZE", "").strip():
        settings["CHUNK_SIZE"] = str(DEFAULT_CHUNK_SIZE)
    return settings


def format_comparison(documents: Sequence[Mapping[str, Any]]) -> str:
    """The saved runs side by side, then how unbounded compares with bounded."""
    rows = [_comparison_row(doc) for doc in documents]
    lines = ["bounded vs unbounded", *format_table([HEADERS, *rows], left_aligned=2)]
    return "\n".join([*lines, _ratios(documents)])


def _comparison_row(doc: Mapping[str, Any]) -> tuple[str, ...]:
    summary = doc["summary"]
    tokens, cost = summary["tokens"], summary["cost_usd"]
    completed = summary["iterations_completed"]
    words = _reply_words(doc)
    return (
        doc["environment"]["reply_limit"],
        doc["status"],
        str(completed),
        f"{words / completed:.1f}" if completed else "-",
        f"{round(tokens['output_tokens'] / completed):,}" if completed else "-",
        f"{tokens['prompt_tokens']:,}",
        f"{tokens['cache_read_tokens']:,}",
        f"{tokens['cache_write_tokens']:,}",
        f"{summary['cache_hit_ratio']:.0%}",
        f"{cost['input_side']:.4f}",
        f"{cost['output']:.4f}",
        f"{cost['total']:.4f}",
    )


def _ratios(documents: Sequence[Mapping[str, Any]]) -> str:
    completed = [doc["summary"]["iterations_completed"] for doc in documents]
    if len(documents) != 2 or completed[0] != completed[1] or not completed[0]:
        return "unbounded / bounded: not compared (both runs must complete the same iterations)"
    bounded, unbounded = documents

    def ratio(value: Callable[[Mapping[str, Any]], float]) -> str:
        base = value(bounded)
        return f"{value(unbounded) / base:.2f}x" if base else "-"

    return "unbounded / bounded: " + ", ".join(
        [
            f"total {ratio(lambda doc: doc['summary']['cost_usd']['total'])}",
            f"output {ratio(lambda doc: doc['summary']['tokens']['output_tokens'])}",
            f"reply words {ratio(_reply_words)}",
        ]
    )


def _reply_words(doc: Mapping[str, Any]) -> int:
    return sum(len((entry["reply"] or "").split()) for entry in doc["iterations"])


def _error(message: str) -> None:
    print(f"{PROG}: {message}", file=sys.stderr)

