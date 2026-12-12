"""A lunch break in a long session, measured: `uv run --env-file .env cache-demo-idle-break`.

Runs the same cached conversation three times, then compares them:

- no-break: the cache stays warm for the whole session.
- keep:     the cache is lost after turn B. The conversation goes on unchanged, so turn B+1
            writes its whole prompt to the cache again.
- compact:  right before the break, one extra request on the warm cache asks for a summary
            of the conversation. After the break the summary replaces the history.

The break is simulated, not waited for: from turn B+1 on, the session id on the first line
of the system prompt changes, so nothing cached before the break can be read. The bill is
the one an expired cache produces. Every other request must read everything cached before
it; an unplanned miss stops the run.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import anthropic

from cache_demo.cache_modes import (
    CacheMode,
    assistant_turn,
    build_request,
    make_session_id,
    user_turn,
)
from cache_demo.chunks import iter_chunks
from cache_demo.cli import EXIT_CODES, EXIT_CONFIG_ERROR, format_header, format_iteration
from cache_demo.config import Config, ConfigError, load_config
from cache_demo.idle_projection import VARIANTS, format_variants, projection_from_document
from cache_demo.idle_chart import write_idle_break_graph
from cache_demo.pricing import PRICING, TokenUsage, compute_cost
from cache_demo.recorder import ExperimentRecorder
from cache_demo.runner import REQUEST_SETTINGS, RunOutcome, _chunk_record, _finish, _stop_reason

PROG = "cache-demo-idle-break"
DEFAULT_CHUNK_SIZE = 12000
DEFAULT_ITERATIONS = 50
DEFAULT_CACHE_TTL = "1h"
CACHED_TTLS = ("5m", "1h")
SUMMARY_WORDS = 1500
# The compaction request: the newest user message of one extra request after turn B.
COMPACTION_REQUEST = (
    "Pause the passages for this one reply. The conversation so far is about to be replaced "
    "by your summary, so instead of one sentence, summarize everything the passages have told "
    f"so far in at most {SUMMARY_WORDS:,} words, so that you could carry on from the next "
    "passage without the earlier ones."
)
# The history after compaction: one user message, the preamble followed by the summary.
SUMMARY_PREAMBLE = "Summary of the conversation so far, which replaces the earlier passages:\n\n"
SIMULATED_EXPIRY = (
    "From turn B+1 on, the session id on the first line of the system prompt changes, so "
    "nothing cached before the break can be read: the bill of an expired cache."
)

EPILOG = f"""\
Runs the conversation three times with the same settings, then compares them.
These are three paid runs: with the defaults (Opus 5.5, xhigh effort, 1h cache, chunk
{DEFAULT_CHUNK_SIZE}, {DEFAULT_ITERATIONS} turns, break after 25) expect about $10-11 in total.

variants:
  no-break  the cache stays warm for all turns
  keep      the cache is lost after turn B; turn B+1 writes the whole conversation again
  compact   before the break one extra request on the warm cache asks for a summary of at most
            {SUMMARY_WORDS:,} words; after the break the summary replaces the history

The break is simulated: {SIMULATED_EXPIRY} Every other request must read everything cached
before it, and an unplanned miss stops the run and skips the rest. The book starts again when
the session outlasts it.

environment variables (as for cache-demo; see cache-demo --help):
  ANTHROPIC_API_KEY  required: your Claude API key
  CLAUDE_MODEL       model id with a price row in pricing.py
  CLAUDE_EFFORT      effort for all three runs
  CACHE_TTL          5m or 1h (default here: {DEFAULT_CACHE_TTL})
  CHUNK_SIZE         characters per turn (default here: {DEFAULT_CHUNK_SIZE})
  ITERATIONS         turns per session (default here: {DEFAULT_ITERATIONS})
  REPLY_LIMIT        bounded or unbounded, as for cache-demo
  BREAK_AFTER        the cache is lost after this turn (default: ITERATIONS / 2)

Each run is saved to data/ with idle-<variant>-b<B> in its name. At the end the command prints
the comparison and saves a chart to images/. --compare FILE FILE FILE redraws both from saved
runs without any request.

exit codes: 0 all three completed, 1 a run stopped (refusal, empty reply, cache miss, summary
cut off) or failed (API error), 2 configuration error, 130 interrupted (Ctrl-C)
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
            "Measure what a lunch break costs a long cached session: no break, a lost cache "
            "with the history kept, and a summary made before the break."
        ),
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--compare", nargs="+", type=Path, metavar="FILE",
                        help="compare saved runs (one per variant) instead of running; free")
    parser.add_argument("--data-dir", default=Path("data"), type=Path,
                        help="folder for the experiment files (default: data)")
    parser.add_argument("--out", default=Path("images"), type=Path,
                        help="folder for the chart (default: images)")
    args = parser.parse_args(argv)
    if args.compare:
        return _compare(args.compare, args.out)

    try:
        config, break_after = load_settings(os.environ)
    except ConfigError as error:
        problems = "\n".join(f"  {line}" for line in str(error).splitlines())
        print(f"{PROG}: configuration error:\n{problems}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    if not config.source_path.is_file():
        print(f"{PROG}: {config.source_path} not found in {Path.cwd()}: run it from the "
              "repository root.", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    config = replace(config, data_dir=args.data_dir)

    client = make_client(config.api_key)
    paths: list[Path] = []
    for variant in VARIANTS:
        recorder = ExperimentRecorder.start(
            config,
            request_settings=REQUEST_SETTINGS,
            extra_environment={"idle_break": idle_break_block(variant, break_after)},
            tag=f"idle-{variant}-b{break_after}",
            note=_note(variant, break_after),
        )
        paths.append(recorder.path)
        print(format_header(config, recorder.path))
        print(f"  idle break: {variant}, after turn {break_after}", flush=True)
        outcome = run_session(
            config, client, recorder, variant, break_after,
            on_request=lambda entry: print(_format_request(entry, config.iterations), flush=True),
        )
        print(f"{outcome.status}: {outcome.iterations_completed}/{config.iterations} turns"
              + (f" ({outcome.reason})" if outcome.reason else "")
              + f", ${recorder.summary['cost_usd']['total']:.4f}\n", flush=True)
        if outcome.status != "completed":
            print(f"skipping the remaining runs: the {variant} run {outcome.status}")
            return EXIT_CODES[outcome.status]
    return _compare(paths, args.out)


def load_settings(environ: Mapping[str, str]) -> tuple[Config, int]:
    """The run settings with this driver's defaults, and the turn after which the cache is
    lost. Every problem is reported in one ConfigError."""
    settings = dict(environ)
    for name, default in (("CHUNK_SIZE", DEFAULT_CHUNK_SIZE), ("ITERATIONS", DEFAULT_ITERATIONS),
                          ("CACHE_TTL", DEFAULT_CACHE_TTL)):
        if not settings.get(name, "").strip():
            settings[name] = str(default)
    errors: list[str] = []
    try:
        config = load_config(settings, PRICING.keys())
    except ConfigError as error:
        errors += str(error).splitlines()
        config = None
    if config is not None and config.cache_ttl not in CACHED_TTLS:
        errors.append(f"CACHE_TTL={config.cache_ttl!r} must be 5m or 1h here: the break needs a "
                      "cache to lose.")
    iterations = config.iterations if config is not None else DEFAULT_ITERATIONS
    raw = settings.get("BREAK_AFTER", "").strip()
    try:
        break_after = int(raw) if raw else iterations // 2
    except ValueError:
        break_after = 0
    if not 1 <= break_after < iterations:
        errors.append(f"BREAK_AFTER={raw or break_after!r} must be a whole number from 1 to "
                      f"{iterations - 1} (ITERATIONS - 1).")
    if errors:
        raise ConfigError("\n".join(errors))
    return config, break_after


def idle_break_block(variant: str, break_after: int) -> dict[str, Any]:
    block: dict[str, Any] = {"variant": variant, "break_after": break_after,
                             "source_repeated": True}
    if variant != "no-break":
        block["simulated_expiry"] = SIMULATED_EXPIRY.replace("B+1", str(break_after + 1))
    if variant == "compact":
        block["compaction_request"] = COMPACTION_REQUEST
        block["summary_preamble"] = SUMMARY_PREAMBLE
    return block


def run_session(
    config: Config,
    client: Any,
    recorder: ExperimentRecorder,
    variant: str,
    break_after: int,
    *,
    session_id_factory: Callable[[], str] = make_session_id,
    clock: Callable[[], float] = time.monotonic,
    on_request: Callable[[dict[str, Any]], None] | None = None,
) -> RunOutcome:
    """One session of `variant`, every request saved before the next one starts."""
    mode = CacheMode(config.cache_ttl)
    pricing = PRICING[config.model]
    session_id = session_id_factory()
    history: list[dict[str, Any]] = []
    previous: TokenUsage | None = None  # the request whose cache the next one must read
    completed = 0

    def send(kind: str, number: int, text: str, chunk: Any, planned: bool):
        request = build_request(mode, session_id, history, text, config.reply_limit)
        started = clock()
        message = client.messages.create(
            model=config.model,
            system=request.system,
            messages=request.messages,
            output_config={"effort": config.effort},
            **REQUEST_SETTINGS,
        )
        latency_ms = round((clock() - started) * 1000)
        texts = [b.text for b in message.content if b.type == "text" and b.text.strip()]
        usage = TokenUsage.from_api(message.usage, mode.write_ttl)
        miss = _cache_miss(kind, number, previous, usage, planned)
        notes = []
        if planned:
            notes.append(f"planned break after turn {break_after}: new session id, so nothing "
                         "cached before it can be read")
        if kind == "compaction":
            notes.append(f"compaction: the summary replaces turns 1 to {break_after}")
        if miss:
            notes.append(miss)
        entry = recorder.add_iteration(
            {
                "iteration": number,
                "kind": kind,
                "session_id": session_id,
                "chunk": _chunk_record(chunk) if chunk is not None else None,
                "request_id": getattr(message, "_request_id", None),
                "latency_ms": latency_ms,
                "stop_reason": message.stop_reason,
                "stop_details": (message.stop_details.model_dump(mode="json")
                                 if message.stop_details else None),
                "reply": "".join(texts),
                "notes": notes,
                "usage_raw": message.usage.model_dump(mode="json"),
            },
            usage,
            compute_cost(pricing, usage),
        )
        if on_request is not None:
            on_request(entry)
        stop = _stop_reason(number, message, texts) or miss
        if stop is None and kind == "compaction" and message.stop_reason != "end_turn":
            stop = (f"the summary request stopped with stop_reason={message.stop_reason}, so "
                    "the summary is incomplete")
        return texts, usage, stop

    try:
        with closing(iter_chunks(config.source_path, config.chunk_size, repeat=True)) as chunks:
            for number, chunk in zip(range(1, config.iterations + 1), chunks):
                planned = variant != "no-break" and number == break_after + 1
                if planned and variant == "compact":
                    texts, _, stop = send("compaction", break_after, COMPACTION_REQUEST, None,
                                          False)
                    if stop is not None:
                        return _finish(recorder, "stopped", stop, completed)
                    history = [user_turn(SUMMARY_PREAMBLE + "".join(texts))]
                if planned:
                    session_id = session_id_factory()  # lunch: the cache is gone
                    previous = None
                texts, usage, stop = send("turn", number, chunk.text, chunk, planned)
                completed = number
                if stop is not None:
                    return _finish(recorder, "stopped", stop, completed)
                history += [user_turn(chunk.text), assistant_turn(texts)]
                previous = usage
    except anthropic.APIError as error:
        return _finish(recorder, "failed", f"{type(error).__name__}: {error}", completed)
    except KeyboardInterrupt:
        return _finish(recorder, "interrupted", "interrupted by the user (Ctrl-C)", completed)
    except Exception as error:
        recorder.finish("failed", f"unexpected {type(error).__name__}: {error}")
        raise
    return _finish(recorder, "completed", None, completed)


def _cache_miss(
    kind: str, number: int, previous: TokenUsage | None, usage: TokenUsage, planned: bool
) -> str | None:
    """Why this request didn't use the cache as planned, or None.

    After the planned break a turn must read nothing and write its prompt; the first turn
    must write; every other request (the compaction request too) must read everything the
    request before it read or wrote.
    """
    what = "the compaction request" if kind == "compaction" else f"turn {number}"
    if planned and usage.cache_read_tokens:
        return (f"{what} read {usage.cache_read_tokens:,} cached tokens after the planned "
                "break, so the expiry was not simulated")
    if previous is None:
        if usage.cache_write_tokens:
            return None
        return (f"{what} wrote nothing to the cache (prompt {usage.prompt_tokens:,} tokens): "
                "raise CHUNK_SIZE")
    expected = previous.cache_read_tokens + previous.cache_write_tokens
    if usage.cache_read_tokens >= expected:
        return None
    return f"cache miss at {what}: read {usage.cache_read_tokens:,} of {expected:,} cached tokens"


def _note(variant: str, break_after: int) -> str:
    return {
        "no-break": f"Idle-break experiment, variant no-break: the cache stays warm; the other "
                    f"variants lose it after turn {break_after}.",
        "keep": f"Idle-break experiment, variant keep: the cache is lost after turn "
                f"{break_after} and the history is kept, so turn {break_after + 1} writes it "
                "all again.",
        "compact": f"Idle-break experiment, variant compact: one extra request summarizes "
                   f"turns 1 to {break_after} on the warm cache; after the break the summary "
                   "replaces the history.",
    }[variant]


def _format_request(entry: Mapping[str, Any], total: int) -> str:
    line = format_iteration(entry, total)
    if entry["kind"] == "compaction":
        return "  summary request: " + line.split(" | ", 1)[1]
    return line


def _compare(paths: Sequence[Path], out: Path) -> int:
    try:
        docs = [json.loads(Path(p).read_text(encoding="utf-8")) for p in paths]
        by_variant = {doc["environment"]["idle_break"]["variant"]: doc for doc in docs}
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"{PROG}: not a set of idle-break runs ({error!r})", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    if sorted(by_variant) != sorted(VARIANTS) or len(docs) != len(VARIANTS):
        print(f"{PROG}: --compare needs one run each of no-break, keep and compact, got "
              f"{', '.join(sorted(by_variant)) or 'none'}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    print(format_measured(by_variant))
    projections = {v: projection_from_document(by_variant[v]) for v in VARIANTS}
    env = by_variant["no-break"]["environment"]
    turns, break_after = env["iterations_requested"], env["idle_break"]["break_after"]
    name = (f"idle_break_measured_{env['model']}_{env['effort']}_{env['cache_ttl']}"
            f"_chunk{env['chunk_size']}_turns{turns}_break{break_after}.png")
    title = (f"Measured: a lunch break after turn {break_after} of {turns}: {env['model']}, "
             f"effort {env['effort']}, {env['cache_ttl']} cache")
    day = by_variant["no-break"]["started_at"][:10]
    subtitle = (f"Three paid runs on {day}. keep: the cache is lost at the break and the whole "
                "history is written again. compact: before the break one extra request "
                "summarizes the history, and the summary replaces it.")
    print()
    print(write_idle_break_graph(projections, out / name, title=title, subtitle=subtitle))
    return 0


def format_measured(by_variant: Mapping[str, Mapping[str, Any]]) -> str:
    """The saved runs side by side, then the measured summary request."""
    env = by_variant["no-break"]["environment"]
    break_after = env["idle_break"]["break_after"]
    projections = {v: projection_from_document(by_variant[v]) for v in VARIANTS}
    header = [
        f"measured idle break: {env['model']} | effort {env['effort']} | cache "
        f"{env['cache_ttl']} | reply {env['reply_limit']} | chunk {env['chunk_size']:,} chars",
        f"  {env['iterations_requested']} turns; the cache is lost after turn {break_after}",
        *(f"  {variant}: {by_variant[variant]['experiment_id']}" for variant in VARIANTS),
    ]
    entries = by_variant["compact"]["iterations"]
    compaction = next(e for e in entries if e["kind"] == "compaction")
    after = next(e for e in entries if e["kind"] == "turn" and e["iteration"] == break_after + 1)
    kept = next(e for e in by_variant["keep"]["iterations"] if e["iteration"] == break_after + 1)
    thinking = (compaction["usage_raw"].get("output_tokens_details") or {}).get("thinking_tokens")
    usage = compaction["usage"]
    measured = [
        f"summary request: read {usage['cache_read_tokens']:,} cached tokens, output "
        f"{usage['output_tokens']:,} tokens (thinking "
        f"{f'{thinking:,}' if thinking is not None else 'not reported'}, summary "
        f"{len(compaction['reply'].split()):,} words), ${compaction['cost_usd']['total']:.4f}",
        f"turn {break_after + 1} prompt: {after['usage']['prompt_tokens']:,} tokens after "
        f"compacting, {kept['usage']['prompt_tokens']:,} with the history kept",
    ]
    return "\n".join([*header, "", format_variants(projections), *measured])
