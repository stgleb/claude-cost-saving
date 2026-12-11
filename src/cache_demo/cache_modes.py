"""The four cache patterns and how each one shapes a request.

All modes send the same conversation; they differ only in the cache_control
marker on the newest user block and in whether the session id at the very start
of the system prompt changes between iterations.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any

_PROMPT_START = (
    "{session_id}\n"
    "The line above is a session identifier; ignore it.\n"
    "You are reading Lewis Carroll's \"Alice's Adventures in Wonderland\" one passage at a time. "
)

# REPLY_LIMIT -> system prompt. "bounded" caps the visible reply (not the thinking); "unbounded"
# is the same prompt without the length limit.
SYSTEM_PROMPT_TEMPLATES = {
    "bounded": _PROMPT_START + (
        "Reply to each passage with exactly one sentence of at most 25 words summarizing what "
        "happens in it. Do not add anything else."
    ),
    "unbounded": _PROMPT_START + "Reply to each passage with a summary of what happens in it.",
}
SYSTEM_PROMPT_TEMPLATE = SYSTEM_PROMPT_TEMPLATES["bounded"]

# What assistant_turn and build_request do; recorded in every experiment file.
HISTORY_POLICY = (
    "Every request re-sends the whole conversation: each earlier passage, each earlier reply as "
    "its text blocks only (thinking blocks are never replayed, in any mode), then the new "
    "passage. In cached modes the new passage's block carries the request's only cache_control "
    "marker."
)

_EXPLANATIONS = {
    "none": (
        "No cache_control markers: every request bills the whole conversation at the base "
        "input price."
    ),
    "5m": (
        "cache_control {type: ephemeral} (5-minute TTL) on the newest user message: each request "
        "reads the earlier conversation from cache and writes only the newly added tokens "
        "(1.25x input)."
    ),
    "1h": (
        "cache_control {type: ephemeral, ttl: 1h} on the newest user message: the same reads as "
        "5m, but newly added tokens are written at the 1-hour price (2x input)."
    ),
    "miss": (
        "cache_control {type: ephemeral, ttl: 1h} on the newest user message, but the session id "
        "at the very start of the system prompt changes every iteration, so nothing is ever read "
        "back: every request writes the whole prompt at the 1-hour price (2x input). Simulates an "
        "expired cache."
    ),
}


class CacheMode(str, Enum):
    NONE = "none"
    FIVE_MINUTES = "5m"
    ONE_HOUR = "1h"
    MISS = "miss"

    @property
    def write_ttl(self) -> str | None:
        """TTL of the cache entries this mode writes (None: it writes none)."""
        return {"none": None, "5m": "5m", "1h": "1h", "miss": "1h"}[self.value]

    @property
    def cache_control(self) -> dict[str, str] | None:
        if self.write_ttl is None:
            return None
        if self.write_ttl == "5m":
            return {"type": "ephemeral"}  # 5 minutes is the API's default TTL
        return {"type": "ephemeral", "ttl": self.write_ttl}

    @property
    def rotates_session_id(self) -> bool:
        return self is CacheMode.MISS

    @property
    def explanation(self) -> str:
        return _EXPLANATIONS[self.value]


@dataclass(frozen=True)
class Request:
    system: list[dict[str, Any]]
    messages: list[dict[str, Any]]


def make_session_id() -> str:
    return secrets.token_hex(4)


def session_ids(mode: CacheMode, factory: Callable[[], str] = make_session_id) -> Iterator[str]:
    """Yield the session id for each iteration: one per run, or a fresh one each time in miss mode.

    A per-run id means two runs started back to back never read each other's cache.
    """
    if mode.rotates_session_id:
        while True:
            yield factory()
    run_id = factory()
    while True:
        yield run_id


def build_system_prompt(session_id: str, reply_limit: str = "bounded") -> str:
    return SYSTEM_PROMPT_TEMPLATES[reply_limit].format(session_id=session_id)


def text_block(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def user_turn(text: str) -> dict[str, Any]:
    """A history entry for a user turn: block form, never carrying a cache marker."""
    return {"role": "user", "content": [text_block(text)]}


def assistant_turn(texts: Sequence[str]) -> dict[str, Any]:
    """A history entry for an assistant turn: its text blocks only (thinking is not replayed)."""
    return {"role": "assistant", "content": [text_block(text) for text in texts]}


def build_request(
    mode: CacheMode,
    session_id: str,
    history: Sequence[dict[str, Any]],
    new_text: str,
    reply_limit: str = "bounded",
) -> Request:
    """System prompt + earlier turns + the new user turn; only the new turn's block is marked."""
    newest_block = text_block(new_text)
    if mode.cache_control is not None:
        newest_block["cache_control"] = mode.cache_control
    return Request(
        system=[text_block(build_system_prompt(session_id, reply_limit))],
        messages=[*history, {"role": "user", "content": [newest_block]}],
    )
