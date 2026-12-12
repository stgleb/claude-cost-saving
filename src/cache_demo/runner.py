"""One experiment: a growing conversation over the source text, one chunk per iteration.

Each iteration appends the next chunk as a new user turn, sends the whole
conversation, records the request's usage and cost, and appends the reply (its
text only) to the history for the next iteration.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from typing import Any

import anthropic

from cache_demo.cache_modes import (
    CacheMode,
    assistant_turn,
    build_request,
    make_session_id,
    session_ids,
    user_turn,
)
from cache_demo.chunks import Chunk, iter_chunks
from cache_demo.config import Config
from cache_demo.pricing import PRICING, ModelPricing, TokenUsage, compute_cost
from cache_demo.recorder import ExperimentRecorder

# Sent with every request and recorded in every experiment file. The replies are a
# single sentence; max_tokens only has to leave room for adaptive thinking.
REQUEST_SETTINGS: Mapping[str, Any] = {"max_tokens": 16000, "thinking": {"type": "adaptive"}}

PREVIEW_CHARS = 80


@dataclass(frozen=True)
class RunOutcome:
    status: str  # completed | stopped | failed | interrupted
    reason: str | None
    iterations_completed: int


def run_experiment(
    config: Config,
    client: Any,
    recorder: ExperimentRecorder,
    *,
    session_id_factory: Callable[[], str] = make_session_id,
    clock: Callable[[], float] = time.monotonic,
    on_iteration: Callable[[dict[str, Any]], None] | None = None,
    require_cache_hits: bool = False,
) -> RunOutcome:
    """Run up to config.iterations requests through `client` (an anthropic.Anthropic).

    Every iteration is saved by `recorder` before the next request starts, and the
    experiment file is always finished with the outcome. Errors other than API
    errors and Ctrl-C are re-raised after marking the file failed.

    In 5m and 1h mode every request should read everything the previous one cached.
    A request that reads less gets a note; with `require_cache_hits` it stops the run
    instead, as does a first request that writes nothing to the cache.
    """
    mode = CacheMode(config.cache_ttl)
    pricing = PRICING[config.model]
    ids = session_ids(mode, session_id_factory)
    history: list[dict[str, Any]] = []
    previous: TokenUsage | None = None
    completed = 0
    try:
        with closing(iter_chunks(config.source_path, config.chunk_size)) as chunks:
            for number, chunk in zip(range(1, config.iterations + 1), chunks):
                session_id = next(ids)
                request = build_request(
                    mode, session_id, history, chunk.text, config.reply_limit
                )
                started = clock()
                message = client.messages.create(
                    model=config.model,
                    system=request.system,
                    messages=request.messages,
                    output_config={"effort": config.effort},
                    **REQUEST_SETTINGS,
                )
                latency_ms = round((clock() - started) * 1000)
                # Blank text blocks are dropped: the API rejects them when sent back.
                texts = [b.text for b in message.content if b.type == "text" and b.text.strip()]
                usage = TokenUsage.from_api(message.usage, mode.write_ttl)
                miss = _cache_miss(mode, pricing, number, previous, usage)
                notes = _notes(mode, pricing, usage)
                if miss is not None and number > 1:
                    notes.append(miss)
                entry = recorder.add_iteration(
                    {
                        "iteration": number,
                        "session_id": session_id,
                        "chunk": _chunk_record(chunk),
                        "request_id": getattr(message, "_request_id", None),
                        "latency_ms": latency_ms,
                        "stop_reason": message.stop_reason,
                        "stop_details": (
                            message.stop_details.model_dump(mode="json")
                            if message.stop_details
                            else None
                        ),
                        "reply": "".join(texts),
                        "notes": notes,
                        "usage_raw": message.usage.model_dump(mode="json"),
                    },
                    usage,
                    compute_cost(pricing, usage),
                )
                completed = number
                if on_iteration is not None:
                    on_iteration(entry)
                stop = _stop_reason(number, message, texts)
                if stop is None and require_cache_hits:
                    stop = miss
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
    reason = None
    if completed < config.iterations:
        reason = f"the source text ran out after {completed} of {config.iterations} iterations"
    return _finish(recorder, "completed", reason, completed)


def _finish(
    recorder: ExperimentRecorder, status: str, reason: str | None, completed: int
) -> RunOutcome:
    recorder.finish(status, reason)
    return RunOutcome(status, reason, completed)


def _stop_reason(number: int, message: Any, texts: Sequence[str]) -> str | None:
    if message.stop_reason == "refusal":
        details = message.stop_details
        category = details.category if details is not None and details.category else "none given"
        return f"iteration {number} was refused (category: {category})"
    if not texts:
        return f"iteration {number} returned no text (stop_reason={message.stop_reason})"
    return None


def _cache_miss(
    mode: CacheMode,
    pricing: ModelPricing,
    number: int,
    previous: TokenUsage | None,
    usage: TokenUsage,
) -> str | None:
    """Why this request didn't hit the cache as it should, or None (5m and 1h mode only).

    The first request has nothing to read, so it must write; every later one must read
    everything the previous request read or wrote.
    """
    if mode.cache_control is None or mode.rotates_session_id:
        return None
    if previous is None:
        if usage.cache_write_tokens:
            return None
        return (
            f"iteration {number} wrote nothing to the cache (prompt {usage.prompt_tokens:,} "
            f"tokens, model minimum {pricing.min_cacheable_tokens:,}): raise CHUNK_SIZE"
        )
    expected = previous.cache_read_tokens + previous.cache_write_tokens
    if usage.cache_read_tokens >= expected:
        return None
    return (
        f"cache miss at iteration {number}: read {usage.cache_read_tokens:,} of the "
        f"{expected:,} tokens cached by iteration {number - 1}"
    )


def _notes(mode: CacheMode, pricing: ModelPricing, usage: TokenUsage) -> list[str]:
    minimum = pricing.min_cacheable_tokens
    if (
        mode.cache_control is not None
        and usage.cache_write_tokens == 0
        and usage.cache_read_tokens == 0
        and usage.prompt_tokens < minimum
    ):
        return [f"no cache activity: prompt {usage.prompt_tokens:,} tokens < model minimum {minimum:,}"]
    return []


def _chunk_record(chunk: Chunk) -> dict[str, Any]:
    flat = " ".join(chunk.text.split())
    preview = flat if len(flat) <= PREVIEW_CHARS else flat[: PREVIEW_CHARS - 3] + "..."
    return {
        "index": chunk.index,
        "start_char": chunk.start,
        "end_char": chunk.end,
        "chars": len(chunk.text),
        "preview": preview,
    }
