import copy
import json
from importlib.metadata import entry_points

import pytest
from conftest import BOOK_TEXT, make_message

from cache_demo.idle_break import COMPACTION_REQUEST, SUMMARY_PREAMBLE, main

SETTINGS = ("ANTHROPIC_API_KEY", "CLAUDE_MODEL", "CLAUDE_EFFORT", "CACHE_TTL", "CHUNK_SIZE",
            "ITERATIONS", "REPLY_LIMIT", "BREAK_AFTER")
SUMMARY = "Alice sat by her sister, then the story went on for a long while."


class CacheSim:
    """Stands in for anthropic.Anthropic and bills like prompt caching does: each request
    reads the longest prefix (system prompt, then message blocks) that an earlier request
    sent, and writes the rest. One character counts as one token."""

    def __init__(self, *, drop_cache_before=None, summary_stop_reason="end_turn"):
        self.messages = self
        self.calls = []
        self._cached = set()
        self._drop_before = drop_cache_before
        self._summary_stop = summary_stop_reason

    def create(self, **params):
        self.calls.append(copy.deepcopy(params))
        if len(self.calls) == self._drop_before:
            self._cached.clear()
        blocks = [params["system"][0]["text"]] + [
            f"{m['role']}:{b['text']}" for m in params["messages"] for b in m["content"]]
        hit = max((n for n in range(1, len(blocks) + 1) if tuple(blocks[:n]) in self._cached),
                  default=0)
        read = sum(map(len, blocks[:hit]))
        self._cached.add(tuple(blocks))
        is_summary = is_compaction(params)
        return make_message(
            SUMMARY if is_summary else f"Reply {len(self.calls)}.",
            input_tokens=0, cache_read=read, cache_write_1h=sum(map(len, blocks)) - read,
            output_tokens=300 if is_summary else 30,
            stop_reason=self._summary_stop if is_summary else "end_turn",
        )


def is_compaction(params):
    return params["messages"][-1]["content"][-1]["text"] == COMPACTION_REQUEST


def session_id(params):
    return params["system"][0]["text"].splitlines()[0]


def without_markers(messages):
    return [{**m, "content": [{k: v for k, v in b.items() if k != "cache_control"}
                              for b in m["content"]]} for m in messages]


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """Run from a directory holding only the book: 6 turns of 400 characters, break after 3."""
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "alice_in_wonderland.txt").write_bytes(BOOK_TEXT.encode("utf-8"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("ITERATIONS", "6")
    monkeypatch.setenv("CHUNK_SIZE", "400")
    monkeypatch.setenv("BREAK_AFTER", "3")


def run(client=None, *args):
    client = client or CacheSim()
    code = main(list(args), make_client=lambda key: client)
    return code, client


def documents(tmp_path):
    docs = [json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "data").glob("*.json")]
    return {doc["environment"]["idle_break"]["variant"]: doc for doc in docs}


def calls_by_variant(client):
    """The calls of each run, split where the session restarts at turn 1."""
    runs, current = [], []
    for params in client.calls:
        if len(params["messages"]) == 1 and current:  # only turn 1 sends a single message
            runs.append(current)
            current = []
        current.append(params)
    runs.append(current)
    return dict(zip(("no-break", "keep", "compact"), runs))


def no_client(api_key):
    raise AssertionError("no API client may be created")


# The command

def test_the_command_is_installed():
    [command] = [ep for ep in entry_points(group="console_scripts")
                 if ep.name == "cache-demo-idle-break"]

    assert command.value == "cache_demo.idle_break:main"


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_explains_the_three_paid_runs(capsys, flag):
    with pytest.raises(SystemExit) as exit_info:
        main([flag], make_client=no_client)

    assert exit_info.value.code == 0
    out = capsys.readouterr().out
    for text in (*SETTINGS, "no-break", "keep", "compact", "three paid runs", "12000", "50",
                 "1h", "--compare"):
        assert text in out


def test_runs_no_break_keep_and_compact_and_saves_each(tmp_path):
    code, _ = run()

    assert code == 0
    docs = documents(tmp_path)
    assert set(docs) == {"no-break", "keep", "compact"}
    for variant, doc in docs.items():
        assert doc["status"] == "completed"
        assert doc["environment"]["cache_ttl"] == "1h"
        assert doc["environment"]["idle_break"]["break_after"] == 3
        assert f"_idle-{variant}-b3_" in doc["experiment_id"]
        assert doc["summary"]["iterations_completed"] == 6


def test_no_break_keeps_one_session_and_every_turn_reads_all_before_it(tmp_path):
    run()

    entries = documents(tmp_path)["no-break"]["iterations"]
    assert len({e["session_id"] for e in entries}) == 1
    for before, entry in zip(entries, entries[1:]):
        cached = before["usage"]["cache_read_tokens"] + before["usage"]["cache_write_tokens"]
        assert entry["usage"]["cache_read_tokens"] == cached


def test_keep_sends_the_same_conversation_after_the_break_under_a_new_session_id(tmp_path):
    _, client = run()

    calls = calls_by_variant(client)
    no_break, keep = calls["no-break"], calls["keep"]
    turn_3, turn_4 = keep[2], keep[3]
    assert without_markers(turn_4["messages"][:len(turn_3["messages"])]) == without_markers(
        turn_3["messages"])
    passages = [[m for m in c["messages"] if m["role"] == "user"] for c in (turn_4, no_break[3])]
    assert passages[0] == passages[1]
    assert session_id(turn_4) != session_id(turn_3)
    entries = documents(tmp_path)["keep"]["iterations"]
    assert entries[3]["usage"]["cache_read_tokens"] == 0
    assert entries[3]["usage"]["cache_write_tokens"] == entries[3]["usage"]["prompt_tokens"]
    assert entries[4]["usage"]["cache_read_tokens"] == entries[3]["usage"]["prompt_tokens"]


def test_compact_asks_for_a_summary_on_the_warm_cache_before_the_break(tmp_path):
    _, client = run()

    compact = calls_by_variant(client)["compact"]
    turn_3, summary_request = compact[2], compact[3]
    assert is_compaction(summary_request)
    assert session_id(summary_request) == session_id(turn_3)
    assert without_markers(summary_request["messages"][:-2]) == without_markers(
        turn_3["messages"])
    assert summary_request["messages"][-2]["role"] == "assistant"
    assert summary_request["messages"][-1]["content"][-1]["cache_control"] == {
        "type": "ephemeral", "ttl": "1h"}
    entries = documents(tmp_path)["compact"]["iterations"]
    compaction = entries[3]
    assert (compaction["kind"], compaction["iteration"]) == ("compaction", 3)
    assert compaction["reply"] == SUMMARY
    turn_3_cached = entries[2]["usage"]["cache_read_tokens"] + entries[2]["usage"][
        "cache_write_tokens"]
    assert compaction["usage"]["cache_read_tokens"] == turn_3_cached


def test_after_compaction_the_session_restarts_from_the_summary_under_a_new_id(tmp_path):
    _, client = run()

    compact = calls_by_variant(client)["compact"]
    turn_4, turn_5 = compact[4], compact[5]
    assert session_id(turn_4) != session_id(compact[3])
    first = turn_4["messages"][0]
    assert first == {"role": "user", "content": [{"type": "text",
                                                  "text": SUMMARY_PREAMBLE + SUMMARY}]}
    assert len(turn_4["messages"]) == 2
    assert without_markers(turn_5["messages"][:2]) == without_markers(turn_4["messages"])
    entries = [e for e in documents(tmp_path)["compact"]["iterations"] if e["kind"] == "turn"]
    assert entries[3]["usage"]["cache_read_tokens"] == 0
    assert entries[4]["usage"]["cache_read_tokens"] == entries[3]["usage"]["prompt_tokens"]


def test_the_compact_file_counts_the_summary_request_apart_from_the_turns(tmp_path):
    run()

    summary = documents(tmp_path)["compact"]["summary"]
    assert (summary["iterations_completed"], summary["requests"]) == (6, 7)


def test_the_planned_break_is_noted_and_not_flagged_as_a_miss(tmp_path):
    run()

    for variant in ("keep", "compact"):
        notes = [note for e in documents(tmp_path)[variant]["iterations"] for note in e["notes"]]
        assert any("planned break" in note for note in notes)
        assert not any("cache miss" in note for note in notes)


def test_the_book_starts_again_when_the_session_outlasts_it(tmp_path, monkeypatch):
    monkeypatch.setenv("CHUNK_SIZE", str(len(BOOK_TEXT) // 2))

    code, _ = run()

    assert code == 0
    entries = documents(tmp_path)["no-break"]["iterations"]
    assert [e["chunk"]["chars"] for e in entries] == [len(BOOK_TEXT) // 2] * 6


# Stopping

def test_an_unplanned_cache_miss_stops_the_run_and_skips_the_rest(tmp_path, capsys):
    code, _ = run(CacheSim(drop_cache_before=3))

    assert code == 1
    docs = documents(tmp_path)
    assert list(docs) == ["no-break"]
    assert docs["no-break"]["status"] == "stopped"
    assert "cache miss at turn 3" in docs["no-break"]["status_reason"]
    assert "skipping" in capsys.readouterr().out


def test_a_summary_cut_off_by_max_tokens_stops_the_compact_run(tmp_path):
    code, _ = run(CacheSim(summary_stop_reason="max_tokens"))

    assert code == 1
    compact = documents(tmp_path)["compact"]
    assert compact["status"] == "stopped"
    assert "max_tokens" in compact["status_reason"]


@pytest.mark.parametrize("name, value", [("BREAK_AFTER", "6"), ("BREAK_AFTER", "0"),
                                         ("BREAK_AFTER", "x"), ("CACHE_TTL", "none"),
                                         ("CACHE_TTL", "miss")])
def test_bad_settings_exit_2_before_any_request(monkeypatch, capsys, name, value):
    monkeypatch.setenv(name, value)

    assert main([], make_client=no_client) == 2

    assert name in capsys.readouterr().err


# The comparison

def test_the_comparison_shows_each_variant_and_the_measured_summary(tmp_path, capsys):
    run(None, "--out", str(tmp_path / "graphs"))

    out = capsys.readouterr().out
    table = [line.split() for line in out.split("measured idle break")[-1].splitlines()
             if line.split() and line.split()[0] in ("no-break", "keep", "compact")]
    assert [row[0] for row in table] == ["no-break", "keep", "compact"]
    assert [row[1] for row in table] == ["6", "6", "7"]
    assert "more than no break" in out
    assert f"summary {len(SUMMARY.split())} words" in out
    [png] = (tmp_path / "graphs").glob("idle_break_measured_*_turns6_break3.png")
    assert png.read_bytes().startswith(b"\x89PNG")


def test_compare_redraws_from_saved_files_without_any_request(tmp_path, capsys):
    run()
    capsys.readouterr()
    paths = [str(p) for p in (tmp_path / "data").glob("*.json")]

    code = main(["--compare", *paths, "--out", str(tmp_path / "again")],
                make_client=no_client)

    assert code == 0
    assert "measured idle break" in capsys.readouterr().out
    assert list((tmp_path / "again").glob("idle_break_measured_*.png"))


def test_compare_needs_one_file_per_variant(tmp_path, capsys):
    run()
    capsys.readouterr()
    [path, *_] = (tmp_path / "data").glob("*.json")

    assert main(["--compare", str(path)], make_client=no_client) == 2

    assert "no-break, keep and compact" in capsys.readouterr().err
