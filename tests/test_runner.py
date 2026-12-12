import itertools
import json
import re

import anthropic
import httpx2
import pytest
from conftest import BOOK_TEXT, FakeClient, make_message

from cache_demo.cache_modes import assistant_turn, user_turn
from cache_demo.config import Config
from cache_demo.recorder import ExperimentRecorder
from cache_demo.runner import REQUEST_SETTINGS, RunOutcome, run_experiment

REFUSAL = {"type": "refusal", "category": "cyber", "explanation": "Declined."}


def start(tmp_path, book, **settings):
    config = Config(api_key="sk-test", source_path=book, data_dir=tmp_path / "data", **settings)
    return config, ExperimentRecorder.start(config, request_settings=REQUEST_SETTINGS)


def run(tmp_path, book, client, *, iterations=3, chunk_size=100, cache_ttl="5m", **options):
    config, recorder = start(
        tmp_path, book, iterations=iterations, chunk_size=chunk_size, cache_ttl=cache_ttl
    )
    outcome = run_experiment(config, client, recorder, **options)
    return outcome, json.loads(recorder.path.read_text(encoding="utf-8"))


def test_each_iteration_sends_one_request_with_the_configured_model_and_effort(tmp_path, book):
    client = FakeClient()

    outcome, doc = run(tmp_path, book, client, iterations=3)

    assert len(client.messages.calls) == 3
    first = client.messages.calls[0]
    assert set(first) == {"model", "max_tokens", "system", "messages", "thinking", "output_config"}
    assert first["model"] == "claude-opus-5-5"
    assert first["max_tokens"] == 16000
    assert first["thinking"] == {"type": "adaptive"}
    assert first["output_config"] == {"effort": "low"}
    assert outcome == RunOutcome("completed", None, 3)
    assert (doc["status"], doc["status_reason"], len(doc["iterations"])) == ("completed", None, 3)


def test_the_conversation_grows_by_one_passage_and_one_text_only_reply_per_iteration(
    tmp_path, book
):
    client = FakeClient(make_message("Reply one."), make_message("Reply two."))

    run(tmp_path, book, client, iterations=3, chunk_size=100)

    # The fake replies start with a thinking block; it must never be sent back.
    assert client.messages.calls[2]["messages"] == [
        user_turn(BOOK_TEXT[0:100]),
        assistant_turn(["Reply one."]),
        user_turn(BOOK_TEXT[100:200]),
        assistant_turn(["Reply two."]),
        {
            "role": "user",
            "content": [
                {"type": "text", "text": BOOK_TEXT[200:300], "cache_control": {"type": "ephemeral"}}
            ],
        },
    ]


def test_blank_text_blocks_are_not_sent_back(tmp_path, book):
    client = FakeClient(make_message(" ", "Reply one."))

    run(tmp_path, book, client, iterations=2)

    assert client.messages.calls[1]["messages"][1] == assistant_turn(["Reply one."])


@pytest.mark.parametrize(
    ("cache_ttl", "expected"),
    [
        ("none", ["id1", "id1", "id1"]),
        ("5m", ["id1", "id1", "id1"]),
        ("1h", ["id1", "id1", "id1"]),
        ("miss", ["id1", "id2", "id3"]),
    ],
)
def test_the_session_id_changes_every_iteration_only_in_miss_mode(
    tmp_path, book, cache_ttl, expected
):
    counter = itertools.count(1)
    client = FakeClient()

    _, doc = run(
        tmp_path, book, client, cache_ttl=cache_ttl, session_id_factory=lambda: f"id{next(counter)}"
    )

    first_lines = [call["system"][0]["text"].split("\n")[0] for call in client.messages.calls]
    assert first_lines == expected
    assert [entry["session_id"] for entry in doc["iterations"]] == expected


def test_each_iteration_records_the_chunk_reply_usage_and_cost(tmp_path, book):
    reply = make_message(
        "Alice is bored.", input_tokens=5, cache_write_5m=600, output_tokens=40, request_id="req_abc"
    )
    times = iter([10.0, 10.25])

    _, doc = run(
        tmp_path, book, FakeClient(reply), iterations=1, chunk_size=100, clock=lambda: next(times)
    )

    entry = doc["iterations"][0]
    assert entry["iteration"] == 1
    assert re.fullmatch(r"[0-9a-f]{8}", entry["session_id"])
    chunk = entry["chunk"]
    assert (chunk["index"], chunk["start_char"], chunk["end_char"], chunk["chars"]) == (0, 0, 100, 100)
    assert chunk["preview"].startswith("Paragraph 1: Alice sat by her sister on the bank. Paragraph 2:")
    assert len(chunk["preview"]) <= 80 and "\n" not in chunk["preview"]
    assert entry["request_id"] == "req_abc"
    assert entry["latency_ms"] == 250
    assert (entry["stop_reason"], entry["stop_details"]) == ("end_turn", None)
    assert entry["reply"] == "Alice is bored."
    assert entry["notes"] == []
    assert entry["usage"]["cache_write_5m_tokens"] == 600
    assert entry["usage_raw"]["cache_creation_input_tokens"] == 600
    assert entry["cost_usd"]["total"] == pytest.approx((5 * 4 + 600 * 5 + 40 * 20) / 1e6)


@pytest.mark.parametrize("cache_ttl", ["5m", "1h", "miss"])
def test_a_prompt_too_short_to_cache_is_noted_in_cached_modes(tmp_path, book, cache_ttl):
    client = FakeClient(make_message("Short.", input_tokens=412))

    _, doc = run(tmp_path, book, client, iterations=1, cache_ttl=cache_ttl)

    assert doc["iterations"][0]["notes"] == [
        "no cache activity: prompt 412 tokens < model minimum 512"
    ]


@pytest.mark.parametrize(
    ("cache_ttl", "reply"),
    [
        ("none", make_message("Short.", input_tokens=412)),
        ("5m", make_message("Cached.", input_tokens=5, cache_write_5m=600)),
    ],
)
def test_no_note_without_caching_or_with_cache_activity(tmp_path, book, cache_ttl, reply):
    _, doc = run(tmp_path, book, FakeClient(reply), iterations=1, cache_ttl=cache_ttl)

    assert doc["iterations"][0]["notes"] == []


def test_a_refusal_is_recorded_and_stops_the_run(tmp_path, book):
    refusal = make_message(stop_reason="refusal", stop_details=REFUSAL, thinking=False)
    client = FakeClient(make_message("Fine."), refusal)

    outcome, doc = run(tmp_path, book, client, iterations=5)

    assert len(client.messages.calls) == 2
    assert outcome == RunOutcome("stopped", "iteration 2 was refused (category: cyber)", 2)
    assert (doc["status"], doc["status_reason"]) == ("stopped", outcome.reason)
    assert doc["iterations"][1]["stop_details"]["category"] == "cyber"


def test_a_reply_without_text_is_recorded_and_stops_the_run(tmp_path, book):
    client = FakeClient(make_message(stop_reason="max_tokens"))

    outcome, doc = run(tmp_path, book, client, iterations=3)

    assert outcome == RunOutcome(
        "stopped", "iteration 1 returned no text (stop_reason=max_tokens)", 1
    )
    assert len(doc["iterations"]) == 1


def test_an_api_error_marks_the_run_failed(tmp_path, book):
    error = anthropic.APIConnectionError(
        request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    )
    client = FakeClient(make_message("Fine."), error)

    outcome, doc = run(tmp_path, book, client, iterations=3)

    assert outcome == RunOutcome("failed", "APIConnectionError: Connection error.", 1)
    assert (doc["status"], len(doc["iterations"])) == ("failed", 1)


def test_ctrl_c_marks_the_run_interrupted(tmp_path, book):
    client = FakeClient(make_message("Fine."), KeyboardInterrupt())

    outcome, doc = run(tmp_path, book, client, iterations=3)

    assert outcome == RunOutcome("interrupted", "interrupted by the user (Ctrl-C)", 1)
    assert doc["status"] == "interrupted"


def test_an_unexpected_error_marks_the_run_failed_and_is_raised(tmp_path, book):
    config, recorder = start(tmp_path, book)

    with pytest.raises(RuntimeError, match="boom"):
        run_experiment(config, FakeClient(RuntimeError("boom")), recorder)

    doc = json.loads(recorder.path.read_text(encoding="utf-8"))
    assert (doc["status"], doc["status_reason"]) == ("failed", "unexpected RuntimeError: boom")


def test_the_run_ends_early_when_the_text_runs_out(tmp_path, book):
    client = FakeClient()

    outcome, doc = run(tmp_path, book, client, iterations=5, chunk_size=len(BOOK_TEXT) // 2 + 1)

    assert len(client.messages.calls) == 2
    assert outcome == RunOutcome(
        "completed", "the source text ran out after 2 of 5 iterations", 2
    )
    assert doc["status_reason"] == outcome.reason


def test_each_saved_iteration_is_passed_to_the_callback(tmp_path, book):
    seen = []

    _, doc = run(tmp_path, book, FakeClient(), iterations=2, on_iteration=seen.append)

    assert seen == doc["iterations"]


def cached(cache_ttl, *, write=0, read=0, input_tokens=4, text="Reply."):
    """A reply whose cache writes are billed at the TTL the mode asks for."""
    writes = {"cache_write_1h": write} if cache_ttl in ("1h", "miss") else {"cache_write_5m": write}
    return make_message(text, input_tokens=input_tokens, cache_read=read, **writes)


@pytest.mark.parametrize("cache_ttl", ["5m", "1h"])
def test_a_request_that_reads_less_than_the_previous_one_cached_is_noted(
    tmp_path, book, cache_ttl
):
    client = FakeClient(cached(cache_ttl, write=600), cached(cache_ttl, read=0, write=1000))

    outcome, doc = run(tmp_path, book, client, iterations=2, cache_ttl=cache_ttl)

    assert outcome.status == "completed"
    assert [entry["notes"] for entry in doc["iterations"]] == [
        [],
        ["cache miss at iteration 2: read 0 of the 600 tokens cached by iteration 1"],
    ]


def test_requests_that_read_everything_cached_before_them_carry_no_note(tmp_path, book):
    client = FakeClient(
        cached("1h", write=600), cached("1h", read=600, write=400), cached("1h", read=1000)
    )

    _, doc = run(tmp_path, book, client, iterations=3, cache_ttl="1h")

    assert [entry["notes"] for entry in doc["iterations"]] == [[], [], []]


def test_miss_mode_is_not_checked_for_cache_misses(tmp_path, book):
    client = FakeClient(cached("miss", write=600), cached("miss", read=0, write=1200))

    _, doc = run(tmp_path, book, client, iterations=2, cache_ttl="miss")

    assert doc["iterations"][1]["notes"] == []


def test_with_require_cache_hits_a_miss_stops_the_run(tmp_path, book):
    client = FakeClient(cached("1h", write=600), cached("1h", read=0, write=1000))

    outcome, doc = run(
        tmp_path, book, client, iterations=4, cache_ttl="1h", require_cache_hits=True
    )

    reason = "cache miss at iteration 2: read 0 of the 600 tokens cached by iteration 1"
    assert len(client.messages.calls) == 2
    assert outcome == RunOutcome("stopped", reason, 2)
    assert (doc["status"], doc["status_reason"], len(doc["iterations"])) == ("stopped", reason, 2)


def test_with_require_cache_hits_a_first_request_that_caches_nothing_stops_the_run(
    tmp_path, book
):
    client = FakeClient(make_message("Short.", input_tokens=412))

    outcome, doc = run(
        tmp_path, book, client, iterations=3, cache_ttl="1h", require_cache_hits=True
    )

    assert outcome == RunOutcome(
        "stopped",
        "iteration 1 wrote nothing to the cache (prompt 412 tokens, model minimum 512): "
        "raise CHUNK_SIZE",
        1,
    )
    assert len(client.messages.calls) == 1
    assert doc["iterations"][0]["notes"] == [
        "no cache activity: prompt 412 tokens < model minimum 512"
    ]


def test_with_require_cache_hits_a_run_that_always_hits_completes(tmp_path, book):
    client = FakeClient(
        cached("1h", write=600), cached("1h", read=600, write=400), cached("1h", read=1000, write=300)
    )

    outcome, _ = run(tmp_path, book, client, iterations=3, cache_ttl="1h", require_cache_hits=True)

    assert outcome == RunOutcome("completed", None, 3)


def test_the_reply_limit_chooses_the_system_prompt(tmp_path, book):
    config = Config(api_key="sk-test", source_path=book, data_dir=tmp_path / "data",
                    iterations=1, reply_limit="unbounded")
    recorder = ExperimentRecorder.start(config, request_settings=REQUEST_SETTINGS)
    client = FakeClient()

    run_experiment(config, client, recorder)

    prompt = client.messages.calls[0]["system"][0]["text"]
    assert prompt.endswith("Reply to each passage with a summary of what happens in it.")
