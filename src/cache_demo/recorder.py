"""Experiment files: one self-contained JSON document per run.

Each file describes the environment that produced it (model, effort, chunk size,
cache mode, source text, the price row used, library versions), so it can be
analysed on its own later. The file is rewritten atomically after every
iteration: a run that crashes or is interrupted still leaves valid JSON holding
every iteration completed so far.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import secrets
from collections.abc import Mapping
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import anthropic

from cache_demo import __version__
from cache_demo.cache_modes import HISTORY_POLICY, SYSTEM_PROMPT_TEMPLATES, CacheMode
from cache_demo.config import Config
from cache_demo.pricing import (
    PRICING,
    PRICING_AS_OF,
    PRICING_SOURCE,
    Cost,
    ModelPricing,
    TokenUsage,
)

# 2 added environment.reply_limit and the reply limit in the experiment id.
# 3 added each entry's kind ("turn" or "compaction"), summary.requests, and the optional
#   environment block and name tag a driver can add (cache-demo-idle-break's idle_break).
SCHEMA_VERSION = 3
FINISHED_STATUSES = ("completed", "stopped", "failed", "interrupted")


class ExperimentRecorder:
    """Holds one experiment document and keeps it saved at `path`."""

    def __init__(self, path: Path, document: dict[str, Any]) -> None:
        self.path = path
        self._doc = document
        self._usage_total = TokenUsage()
        self._cost_total = Cost()

    @classmethod
    def start(
        cls,
        config: Config,
        *,
        request_settings: Mapping[str, Any],
        started_at: datetime | None = None,
        run_id: str | None = None,
        extra_environment: Mapping[str, Any] | None = None,
        tag: str | None = None,
        note: str | None = None,
    ) -> ExperimentRecorder:
        """Create the experiment file (status "running") and return its recorder.

        `request_settings` are the fixed request parameters (max_tokens, thinking, ...)
        copied into the environment block. A driver can add its own `extra_environment`
        keys, a `tag` placed before the run id in the name, and a `note` appended to the
        description.
        """
        started_at = (started_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
        experiment_id = "_".join(
            [
                started_at.strftime("%Y%m%dT%H%M%SZ"),
                config.model,
                config.effort,
                config.cache_ttl,
                config.reply_limit,
                f"chunk{config.chunk_size}",
                f"iter{config.iterations}",
                *([tag] if tag else []),
                run_id or secrets.token_hex(3),
            ]
        )
        document = {
            "schema_version": SCHEMA_VERSION,
            "experiment_id": experiment_id,
            "description": _describe(config) + (f" {note}" if note else ""),
            "status": "running",
            "status_reason": None,
            "started_at": _timestamp(started_at),
            "finished_at": None,
            "environment": {**_environment(config, request_settings),
                            **(extra_environment or {})},
            "pricing": _pricing_block(PRICING[config.model]),
            "summary": _summary(0, 0, TokenUsage(), Cost()),
            "iterations": [],
        }
        config.data_dir.mkdir(parents=True, exist_ok=True)
        recorder = cls(config.data_dir / f"{experiment_id}.json", document)
        recorder._save()
        return recorder

    @property
    def summary(self) -> dict[str, Any]:
        return self._doc["summary"]

    def add_iteration(
        self, record: Mapping[str, Any], usage: TokenUsage, cost: Cost
    ) -> dict[str, Any]:
        """Append one iteration, update the session totals, save, and return the entry.

        `record` holds what the runner observed (iteration number, session id, chunk,
        reply, ...); its "kind" defaults to "turn". Usage, cost, hit ratio and running totals
        are added here.
        """
        self._usage_total += usage
        self._cost_total += cost
        entry = {
            "kind": "turn",
            **record,
            "usage": _usage_block(usage),
            "cost_usd": _cost_block(cost),
            "cache_hit_ratio": _hit_ratio(usage),
            "session_totals": {
                "tokens": _usage_block(self._usage_total),
                "cost_usd": _cost_block(self._cost_total),
            },
        }
        self._doc["iterations"].append(entry)
        entries = self._doc["iterations"]
        turns = sum(1 for e in entries if e["kind"] == "turn")
        self._doc["summary"] = _summary(turns, len(entries), self._usage_total, self._cost_total)
        self._save()
        return entry

    def finish(
        self, status: str, reason: str | None = None, *, finished_at: datetime | None = None
    ) -> None:
        if status not in FINISHED_STATUSES:
            raise ValueError(f"status must be one of {', '.join(FINISHED_STATUSES)}: {status!r}")
        self._doc["status"] = status
        self._doc["status_reason"] = reason
        self._doc["finished_at"] = _timestamp(finished_at or datetime.now(timezone.utc))
        self._save()

    def _save(self) -> None:
        # Write a sibling file, then rename it over the target: readers never see half a file.
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self._doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)


def _timestamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _describe(config: Config) -> str:
    return (
        f"Prompt-caching experiment on {config.model} (effort={config.effort}), "
        f"cache_ttl={config.cache_ttl}, reply_limit={config.reply_limit}, "
        f"chunk_size={config.chunk_size} characters, "
        f"{config.iterations} iterations over {config.source_path.name}. Each iteration appends "
        "the next chunk of the text to one growing conversation, sends it, and records that "
        "request's token usage and USD cost plus the running session totals."
    )


def _environment(config: Config, request_settings: Mapping[str, Any]) -> dict[str, Any]:
    source = config.source_path.read_bytes()
    return {
        "model": config.model,
        "effort": config.effort,
        "cache_ttl": config.cache_ttl,
        "cache_mode_explanation": CacheMode(config.cache_ttl).explanation,
        "reply_limit": config.reply_limit,
        "chunk_size": config.chunk_size,
        "chunk_unit": "characters",
        "iterations_requested": config.iterations,
        **request_settings,
        "source_file": config.source_path.name,
        "source_chars": len(source.decode("utf-8")),
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "system_prompt_template": SYSTEM_PROMPT_TEMPLATES[config.reply_limit],
        "history_policy": HISTORY_POLICY,
        "cache_demo_version": __version__,
        "anthropic_sdk_version": anthropic.__version__,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
    }


def _pricing_block(pricing: ModelPricing) -> dict[str, Any]:
    long_prompt = None
    if pricing.long_prompt_threshold is not None and pricing.long_prompt_rates is not None:
        long_prompt = {
            "above_prompt_tokens": pricing.long_prompt_threshold,
            **asdict(pricing.long_prompt_rates),
        }
    return {
        "unit": "USD per million tokens",
        **asdict(pricing.rates),
        "min_cacheable_tokens": pricing.min_cacheable_tokens,
        "long_prompt": long_prompt,
        "source": PRICING_SOURCE,
        "as_of": PRICING_AS_OF,
    }


def _usage_block(usage: TokenUsage) -> dict[str, int]:
    return {
        **asdict(usage),
        "cache_write_tokens": usage.cache_write_tokens,
        "prompt_tokens": usage.prompt_tokens,
    }


def _cost_block(cost: Cost) -> dict[str, float]:
    return {
        **asdict(cost),
        "input_side": cost.input_side,
        "total": cost.total,
        "saved_vs_no_cache": cost.saved_vs_no_cache,
    }


def _hit_ratio(usage: TokenUsage) -> float:
    """Share of the prompt that was read from cache."""
    return usage.cache_read_tokens / usage.prompt_tokens if usage.prompt_tokens else 0.0


def _summary(iterations: int, requests: int, usage: TokenUsage, cost: Cost) -> dict[str, Any]:
    """`iterations` counts turns; `requests` also counts any compaction request."""
    baseline = cost.no_cache_baseline
    return {
        "iterations_completed": iterations,
        "requests": requests,
        "tokens": _usage_block(usage),
        "cost_usd": {
            **_cost_block(cost),
            "saved_pct": 100 * cost.saved_vs_no_cache / baseline if baseline else 0.0,
        },
        "cache_hit_ratio": _hit_ratio(usage),
    }
