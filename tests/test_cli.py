import json
import subprocess
import sys

import anthropic
import httpx2
import pytest
from conftest import BOOK_TEXT, FakeClient, make_message

from cache_demo.cli import format_header, format_iteration, main
from cache_demo.config import Config
from cache_demo.pricing import Cost, TokenUsage
from cache_demo.recorder import ExperimentRecorder

SETTINGS = ("ANTHROPIC_API_KEY", "CLAUDE_MODEL", "CLAUDE_EFFORT", "CACHE_TTL", "CHUNK_SIZE",
            "ITERATIONS", "REPLY_LIMIT")


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """Run from an empty directory with none of the experiment settings exported."""
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)


def no_client(api_key):
    raise AssertionError("no API client may be created")


def add_book(tmp_path):
    (tmp_path / "alice_in_wonderland.txt").write_bytes(BOOK_TEXT.encode("utf-8"))


def test_help_lists_every_setting(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["--help"], make_client=no_client)

    assert exit_info.value.code == 0
    out = capsys.readouterr().out
    for text in (*SETTINGS, "none", "5m", "1h", "miss", "bounded", "unbounded",
                 "claude-opus-5-5", "1024"):
        assert text in out


def test_python_dash_m_runs_the_cli():
    result = subprocess.run(
        [sys.executable, "-m", "cache_demo", "--help"], capture_output=True, text=True, check=False
    )

    assert result.returncode == 0
    assert "CACHE_TTL" in result.stdout


def test_invalid_settings_exit_2_listing_every_problem(monkeypatch, capsys, tmp_path):
    add_book(tmp_path)
    monkeypatch.setenv("CLAUDE_MODEL", "bogus")

    assert main([], make_client=no_client) == 2

    err = capsys.readouterr().err
    assert "ANTHROPIC_API_KEY" in err and "'bogus'" in err
    assert not (tmp_path / "data").exists()


def test_a_missing_source_file_exits_2(monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")

    assert main([], make_client=no_client) == 2

    assert "alice_in_wonderland.txt" in capsys.readouterr().err


def test_a_run_prints_one_line_per_iteration_and_a_summary(monkeypatch, capsys, tmp_path):
    add_book(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", " sk-test ")
    monkeypatch.setenv("ITERATIONS", "2")
    keys = []

    def make_client(api_key):
        keys.append(api_key)
        return FakeClient()

    assert main([], make_client=make_client) == 0

    assert keys == ["sk-test"]
    [path] = (tmp_path / "data").glob("*.json")
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["status"] == "completed"
    assert (doc["environment"]["max_tokens"], doc["environment"]["thinking"]) == (
        16000, {"type": "adaptive"}
    )
    out = capsys.readouterr().out
    lines = [line for line in out.splitlines() if "| prompt" in line]
    assert [line.split(" | ")[:2] for line in lines] == [["1/2", "prompt 400"], ["2/2", "prompt 400"]]
    assert "completed: 2/2 iterations" in out
    assert f"data/{path.name}" in out


@pytest.mark.parametrize(
    ("response", "exit_code"),
    [
        (make_message(stop_reason="refusal", stop_details={"type": "refusal"}, thinking=False), 1),
        (anthropic.APIConnectionError(request=httpx2.Request("POST", "https://x.invalid")), 1),
        (KeyboardInterrupt(), 130),
    ],
    ids=["refused", "failed", "interrupted"],
)
def test_the_exit_code_says_how_the_run_ended(monkeypatch, tmp_path, response, exit_code):
    add_book(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")

    assert main([], make_client=lambda api_key: FakeClient(response)) == exit_code


def entries(book, tmp_path, *iterations):
    recorder = ExperimentRecorder.start(
        Config(api_key="sk-test", source_path=book, data_dir=tmp_path / "data"),
        request_settings={},
    )
    return [recorder.add_iteration(*iteration) for iteration in iterations]


def test_an_iteration_line_shows_tokens_cost_and_session_savings(book, tmp_path):
    _, second = entries(
        book,
        tmp_path,
        ({"iteration": 1, "notes": []}, TokenUsage(input_tokens=1000, output_tokens=50),
         Cost(input=0.004, output=0.001, no_cache_baseline=0.005)),
        ({"iteration": 2, "notes": []},
         TokenUsage(input_tokens=5, cache_write_5m_tokens=372, cache_read_tokens=1000,
                    output_tokens=58),
         Cost(input=0.00002, cache_write_5m=0.00186, cache_read=0.0002, output=0.00116,
              no_cache_baseline=0.00665)),
    )

    assert format_iteration(second, 10) == (
        " 2/10 | prompt 1,377 | uncached 5 | write 372 | read 1,000 | out 58 | $0.0032"
        " | session $0.0082 | saved 29%"
    )


def test_notes_are_printed_under_their_iteration_line(book, tmp_path):
    [entry] = entries(
        book,
        tmp_path,
        ({"iteration": 1, "notes": ["no cache activity: prompt 412 tokens < model minimum 512"]},
         TokenUsage(input_tokens=412, output_tokens=30),
         Cost(input=0.001648, output=0.0006, no_cache_baseline=0.002248)),
    )

    line, note = format_iteration(entry, 3).splitlines()
    assert line.startswith("1/3 | prompt 412 |")
    assert note == "    note: no cache activity: prompt 412 tokens < model minimum 512"


def test_the_header_names_every_setting_including_the_reply_limit(book, tmp_path):
    config = Config(api_key="sk-test", cache_ttl="1h", reply_limit="unbounded", source_path=book,
                    data_dir=tmp_path / "data")

    first, *_ = format_header(config, tmp_path / "data" / "run.json").splitlines()

    assert first == (
        "cache-demo: claude-opus-5-5 | effort low | cache_ttl 1h | reply unbounded"
        " | chunk 1,024 chars | 10 iterations"
    )
