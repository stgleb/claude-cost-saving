import copy
import re
from itertools import islice

import pytest
from anthropic.types import Usage

from cache_demo.cache_modes import (
    SYSTEM_PROMPT_TEMPLATE,
    SYSTEM_PROMPT_TEMPLATES,
    CacheMode,
    assistant_turn,
    build_request,
    make_session_id,
    session_ids,
    user_turn,
)
from cache_demo.config import VALID_CACHE_TTLS, VALID_REPLY_LIMITS
from cache_demo.pricing import TokenUsage

HISTORY = [
    user_turn("First passage."),
    assistant_turn(["A one-sentence summary."]),
]


def all_blocks(request):
    yield from request.system
    for message in request.messages:
        yield from message["content"]


def without_markers(blocks):
    return [{k: v for k, v in block.items() if k != "cache_control"} for block in blocks]


def test_none_mode_sends_no_cache_control_anywhere():
    request = build_request(CacheMode.NONE, "deadbeef", HISTORY, "Second passage.")

    assert not any("cache_control" in block for block in all_blocks(request))


@pytest.mark.parametrize(
    ("mode", "expected_marker"),
    [
        (CacheMode.FIVE_MINUTES, {"type": "ephemeral"}),
        (CacheMode.ONE_HOUR, {"type": "ephemeral", "ttl": "1h"}),
        (CacheMode.MISS, {"type": "ephemeral", "ttl": "1h"}),
    ],
)
def test_cached_modes_put_one_marker_on_the_newest_user_block(mode, expected_marker):
    request = build_request(mode, "deadbeef", HISTORY, "Second passage.")

    newest = request.messages[-1]
    assert newest["role"] == "user"
    assert newest["content"][-1] == {
        "type": "text",
        "text": "Second passage.",
        "cache_control": expected_marker,
    }
    assert sum("cache_control" in block for block in all_blocks(request)) == 1


def test_the_session_id_is_the_very_start_of_the_prompt():
    request = build_request(CacheMode.MISS, "deadbeef", [], "First passage.")

    assert request.system[0]["type"] == "text"
    assert request.system[0]["text"].startswith("deadbeef\n")


def test_building_a_request_leaves_the_history_untouched():
    history = copy.deepcopy(HISTORY)

    build_request(CacheMode.FIVE_MINUTES, "deadbeef", history, "Second passage.")

    assert history == HISTORY


def test_consecutive_requests_share_their_prefix_apart_from_the_moved_marker():
    first = build_request(CacheMode.FIVE_MINUTES, "deadbeef", [], "First passage.")
    history = [user_turn("First passage."), assistant_turn(["A summary."])]
    second = build_request(CacheMode.FIVE_MINUTES, "deadbeef", history, "Second passage.")

    assert second.system == first.system
    for earlier, later in zip(first.messages, second.messages):
        assert earlier["role"] == later["role"]
        assert without_markers(earlier["content"]) == without_markers(later["content"])
    assert [m["role"] for m in second.messages] == ["user", "assistant", "user"]


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (CacheMode.NONE, ["aaaa", "aaaa", "aaaa"]),
        (CacheMode.FIVE_MINUTES, ["aaaa", "aaaa", "aaaa"]),
        (CacheMode.ONE_HOUR, ["aaaa", "aaaa", "aaaa"]),
        (CacheMode.MISS, ["aaaa", "bbbb", "cccc"]),
    ],
)
def test_session_id_is_fixed_for_a_run_except_in_miss_mode(mode, expected):
    factory = iter(["aaaa", "bbbb", "cccc"]).__next__

    assert list(islice(session_ids(mode, factory), 3)) == expected


def test_session_ids_are_eight_random_hex_characters():
    first, second = make_session_id(), make_session_id()

    assert re.fullmatch(r"[0-9a-f]{8}", first)
    assert first != second


@pytest.mark.parametrize(
    ("mode", "expected_5m", "expected_1h"),
    [
        (CacheMode.FIVE_MINUTES, 100, 0),
        (CacheMode.ONE_HOUR, 0, 100),
        (CacheMode.MISS, 0, 100),
    ],
)
def test_writes_without_a_ttl_breakdown_are_billed_at_the_ttl_the_mode_requested(
    mode, expected_5m, expected_1h
):
    usage = TokenUsage.from_api(
        Usage(input_tokens=1, output_tokens=1, cache_creation_input_tokens=100), mode.write_ttl
    )

    assert (usage.cache_write_5m_tokens, usage.cache_write_1h_tokens) == (expected_5m, expected_1h)


def test_every_cache_ttl_the_config_accepts_is_a_runnable_mode():
    assert [CacheMode(ttl).value for ttl in VALID_CACHE_TTLS] == list(VALID_CACHE_TTLS)


def test_every_mode_explains_itself_for_the_experiment_file():
    explanations = {mode: mode.explanation for mode in CacheMode}

    assert all(explanations.values())
    assert len(set(explanations.values())) == len(CacheMode)


# The prompt every run before REPLY_LIMIT existed used, byte for byte.
ORIGINAL_PROMPT = (
    "{session_id}\n"
    "The line above is a session identifier; ignore it.\n"
    "You are reading Lewis Carroll's \"Alice's Adventures in Wonderland\" one passage at a time. "
    "Reply to each passage with exactly one sentence of at most 25 words summarizing what "
    "happens in it. Do not add anything else."
)


def test_the_bounded_prompt_is_the_original_one_sentence_prompt():
    assert SYSTEM_PROMPT_TEMPLATES["bounded"] == SYSTEM_PROMPT_TEMPLATE == ORIGINAL_PROMPT


def test_the_unbounded_prompt_drops_only_the_length_limit():
    shared = ORIGINAL_PROMPT.split("Reply to each passage")[0]

    assert SYSTEM_PROMPT_TEMPLATES["unbounded"] == (
        shared + "Reply to each passage with a summary of what happens in it."
    )


def test_the_reply_limit_picks_the_system_prompt():
    bounded = build_request(CacheMode.ONE_HOUR, "deadbeef", HISTORY, "Second passage.")
    unbounded = build_request(
        CacheMode.ONE_HOUR, "deadbeef", HISTORY, "Second passage.", reply_limit="unbounded"
    )

    assert bounded.system[0]["text"] == ORIGINAL_PROMPT.format(session_id="deadbeef")
    assert unbounded.system[0]["text"] == SYSTEM_PROMPT_TEMPLATES["unbounded"].format(
        session_id="deadbeef"
    )
    assert unbounded.messages == bounded.messages


def test_every_reply_limit_the_config_accepts_has_a_prompt():
    assert set(SYSTEM_PROMPT_TEMPLATES) == set(VALID_REPLY_LIMITS)
