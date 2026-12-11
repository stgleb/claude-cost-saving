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
) -> RunOutcome:
    """Run up to config.iterations requests through `client` (an anthropic.Anthropic).

    Every iteration is saved by `recorder` before the next request starts, and the
    experiment file is always finished with the outcome. Errors other than API
    errors and Ctrl-C are re-raised after marking the file failed.
    """
    mode = CacheMode(config.cache_ttl)
    pricing = PRICING[config.model]
    ids = session_ids(mode, session_id_factory)
    history: list[dict[str, Any]] = []
    completed = 0
    try:
        with closing(iter_chunks(config.source_path, config.chunk_size)) as chunks:
            for number, chunk in zip(range(1, config.iterations + 1), chunks):
                session_id = next(ids)
                request = build_request(mode, session_id, history, chunk.text)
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
                        "notes": _notes(mode, pricing, usage),
                        "usage_raw": message.usage.model_dump(mode="json"),
                    },
                    usage,
                    compute_cost(pricing, usage),
                )
                completed = number
                if on_iteration is not None:
                    on_iteration(entry)
                stop = _stop_reason(number, message, texts)
                if stop is not None:
                    return _finish(recorder, "stopped", stop, completed)
                history += [user_turn(chunk.text), assistant_turn(texts)]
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
