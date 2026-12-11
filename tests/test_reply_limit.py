import json
from importlib.metadata import entry_points

import anthropic
import httpx2
import pytest
from conftest import BOOK_TEXT, FakeClient, make_message

from cache_demo.reply_limit import main

SETTINGS = ("ANTHROPIC_API_KEY", "CLAUDE_MODEL", "CLAUDE_EFFORT", "CACHE_TTL", "CHUNK_SIZE",
            "ITERATIONS", "REPLY_LIMIT")
ONE_HOUR_MARKER = {"type": "ephemeral", "ttl": "1h"}


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """Run from a directory holding only the book, with a key and two iterations set."""
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "alice_in_wonderland.txt").write_bytes(BOOK_TEXT.encode("utf-8"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("ITERATIONS", "2")


def hits(*texts, output_tokens=30):
    """One reply per text, each reading everything the previous one cached (1h writes)."""
    replies, cached = [], 0
    for text in texts:
        write = 600 if cached == 0 else 400
        replies.append(make_message(text, input_tokens=4, cache_read=cached, cache_write_1h=write,
                                    output_tokens=output_tokens))
        cached += write
    return replies


def no_client(api_key):
    raise AssertionError("no API client may be created")


def documents(tmp_path):
    docs = [json.loads(path.read_text(encoding="utf-8"))
            for path in (tmp_path / "data").glob("*.json")]
    return {doc["environment"]["reply_limit"]: doc for doc in docs}


def comparison_rows(out):
    table = out.split("bounded vs unbounded")[-1].split("unbounded / bounded:")[0]
    return {line.split()[0]: line.split() for line in table.splitlines()
            if line.split() and line.split()[0] in ("bounded", "unbounded")}


def test_the_command_is_installed():
    [command] = [ep for ep in entry_points(group="console_scripts")
                 if ep.name == "cache-demo-reply-limit"]

    assert command.value == "cache_demo.reply_limit:main"


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_explains_what_the_driver_fixes_and_that_it_costs_money(capsys, flag):
    with pytest.raises(SystemExit) as exit_info:
        main([flag], make_client=no_client)

    assert exit_info.value.code == 0
    out = capsys.readouterr().out
    for text in (*SETTINGS, "bounded", "unbounded", "1h", "1470", "two paid runs"):
        assert text in out


def test_runs_bounded_then_unbounded_with_a_1h_cache_whatever_the_environment_says(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("CACHE_TTL", "none")
    monkeypatch.setenv("REPLY_LIMIT", "unbounded")
    client = FakeClient(*hits("One.", "Two."), *hits("One.", "Two."))

    assert main([], make_client=lambda api_key: client) == 0

    docs = documents(tmp_path)
    assert set(docs) == {"bounded", "unbounded"}
    assert {doc["environment"]["cache_ttl"] for doc in docs.values()} == {"1h"}
    assert {doc["status"] for doc in docs.values()} == {"completed"}
    prompts = [call["system"][0]["text"] for call in client.messages.calls]
    assert ["25 words" in prompt for prompt in prompts] == [True, True, False, False]
    markers = [call["messages"][-1]["content"][-1]["cache_control"]
               for call in client.messages.calls]
    assert markers == [ONE_HOUR_MARKER] * 4


@pytest.mark.parametrize(("chunk_size", "expected"), [(None, 1470), ("", 1470), ("2000", 2000)])
def test_chunk_size_defaults_to_1470_so_the_first_request_can_be_cached(
    monkeypatch, tmp_path, chunk_size, expected
):
    if chunk_size is not None:
        monkeypatch.setenv("CHUNK_SIZE", chunk_size)
    client = FakeClient(*hits("One.", "Two."), *hits("One.", "Two."))

    main([], make_client=lambda api_key: client)

    assert {doc["environment"]["chunk_size"] for doc in documents(tmp_path).values()} == {expected}


def test_the_comparison_puts_both_variants_side_by_side(tmp_path, capsys):
    client = FakeClient(*hits("Alice falls.", "Alice lands.", output_tokens=100),
                        *hits("Alice falls down a very deep well.",
                              "Alice lands on a heap of leaves.", output_tokens=150))

    main([], make_client=lambda api_key: client)

    out = capsys.readouterr().out
    rows = comparison_rows(out)
    assert rows["bounded"][:5] == ["bounded", "completed", "2", "2.0", "100"]
    assert rows["unbounded"][:5] == ["unbounded", "completed", "2", "7.0", "150"]
    assert "output 1.50x, reply words 3.50x" in out


def test_a_cache_miss_stops_the_bounded_run_and_skips_the_unbounded_one(tmp_path, capsys):
    miss = make_message("Two.", input_tokens=4, cache_write_1h=1000)
    client = FakeClient(hits("One.")[0], miss)

    assert main([], make_client=lambda api_key: client) == 1

    assert len(client.messages.calls) == 2
    assert set(documents(tmp_path)) == {"bounded"}
    out = capsys.readouterr().out
    assert "stopped: 2/2 iterations (cache miss at iteration 2" in out
    assert "skipping the unbounded run: the bounded run stopped" in out
    assert set(comparison_rows(out)) == {"bounded"}


def test_an_unbounded_run_that_fails_exits_1_and_is_still_compared(tmp_path, capsys):
    error = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://x.invalid"))
    client = FakeClient(*hits("One.", "Two."), error)

    assert main([], make_client=lambda api_key: client) == 1

    out = capsys.readouterr().out
    rows = comparison_rows(out)
    assert rows["unbounded"][:5] == ["unbounded", "failed", "0", "-", "-"]
    assert "unbounded / bounded: not compared" in out


def test_ctrl_c_exits_130_without_starting_the_unbounded_run(tmp_path):
    client = FakeClient(KeyboardInterrupt())

    assert main([], make_client=lambda api_key: client) == 130

    assert set(documents(tmp_path)) == {"bounded"}


def test_invalid_settings_exit_2_before_any_request(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CLAUDE_MODEL", "bogus")

    assert main([], make_client=no_client) == 2

    assert "'bogus'" in capsys.readouterr().err
    assert not (tmp_path / "data").exists()


def test_a_missing_book_exits_2(tmp_path, capsys):
    (tmp_path / "alice_in_wonderland.txt").unlink()

    assert main([], make_client=no_client) == 2

    assert "alice_in_wonderland.txt" in capsys.readouterr().err
