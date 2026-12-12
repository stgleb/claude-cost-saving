import json
from datetime import datetime, timedelta, timezone

import pytest

from cache_demo.config import Config
from cache_demo.pricing import Cost, TokenUsage
from cache_demo.recorder import ExperimentRecorder
from cache_demo.report import main

T0 = datetime(2026, 12, 11, 9, 0, 0, tzinfo=timezone.utc)

# Per-iteration usage and cost by mode; each test run repeats it for every iteration.
PER_ITERATION = {
    "none": (TokenUsage(input_tokens=1000, output_tokens=50),
             Cost(input=0.004, output=0.001, no_cache_baseline=0.005)),
    "5m": (TokenUsage(input_tokens=10, cache_write_5m_tokens=190, cache_read_tokens=800,
                      output_tokens=50),
           Cost(input=0.00004, cache_write_5m=0.00095, cache_read=0.00016, output=0.001,
                no_cache_baseline=0.005)),
    "1h": (TokenUsage(input_tokens=10, cache_write_1h_tokens=190, cache_read_tokens=800,
                      output_tokens=50),
           Cost(input=0.00004, cache_write_1h=0.00152, cache_read=0.00016, output=0.001,
                no_cache_baseline=0.005)),
    "miss": (TokenUsage(input_tokens=10, cache_write_1h_tokens=990, output_tokens=50),
             Cost(input=0.00004, cache_write_1h=0.00792, output=0.001, no_cache_baseline=0.005)),
}


def record(tmp_path, book, cache_ttl, *, minutes=0, effort="low", iterations=2, completed=None,
           status="completed", reason=None, reply_limit="bounded"):
    config = Config(api_key="sk-test", effort=effort, cache_ttl=cache_ttl, iterations=iterations,
                    reply_limit=reply_limit, source_path=book, data_dir=tmp_path / "data")
    recorder = ExperimentRecorder.start(config, request_settings={},
                                        started_at=T0 + timedelta(minutes=minutes))
    usage, cost = PER_ITERATION[cache_ttl]
    for number in range(1, (iterations if completed is None else completed) + 1):
        recorder.add_iteration({"iteration": number}, usage, cost)
    recorder.finish(status, reason)
    return recorder.path


def report(tmp_path, capsys, *args):
    code = main([str(tmp_path / "data"), *args])
    out, err = capsys.readouterr()
    return code, out, err


def rows(out):
    """Table rows as lists of cells, keyed by nothing: in printed order."""
    return [line.split() for line in out.splitlines()
            if line.split() and line.split()[0] in PER_ITERATION]


def test_rows_show_tokens_costs_savings_and_cost_relative_to_no_caching(tmp_path, book, capsys):
    for minutes, mode in enumerate(["none", "5m", "1h", "miss"]):
        record(tmp_path, book, mode, minutes=minutes)

    code, out, _ = report(tmp_path, capsys)

    assert code == 0
    assert "claude-opus-5-5 | effort low | chunk 1,024 chars | 2 iterations" in out
    assert rows(out) == [
        ["none", "bounded", "completed", "2", "2,000", "0", "0", "0%", "0.0080", "0.0020", "0.0100", "0%", "1.00x"],
        ["5m", "bounded", "completed", "2", "2,000", "1,600", "380", "80%", "0.0023", "0.0020", "0.0043", "57%", "0.43x"],
        ["1h", "bounded", "completed", "2", "2,000", "1,600", "380", "80%", "0.0034", "0.0020", "0.0054", "46%", "0.54x"],
        ["miss", "bounded", "completed", "2", "2,000", "0", "1,980", "0%", "0.0159", "0.0020", "0.0179", "-79%", "1.79x"],
    ]


def test_runs_are_grouped_by_settings_and_ordered_none_5m_1h_miss(tmp_path, book, capsys):
    for minutes, mode in enumerate(["miss", "1h", "none", "5m"]):
        record(tmp_path, book, mode, minutes=minutes)
    record(tmp_path, book, "5m", minutes=9, effort="high")

    _, out, _ = report(tmp_path, capsys)

    high, low = out.split("claude-opus-5-5 | effort low")
    assert "claude-opus-5-5 | effort high" in high
    assert [row[0] for row in rows(high)] == ["5m"]
    assert [row[0] for row in rows(low)] == ["none", "5m", "1h", "miss"]


def test_only_runs_with_as_many_iterations_as_the_none_run_are_compared(tmp_path, book, capsys):
    record(tmp_path, book, "none")
    record(tmp_path, book, "5m", minutes=1, completed=1, status="stopped", reason="refused")

    _, out, _ = report(tmp_path, capsys)

    stopped = rows(out)[1]
    assert stopped[:4] == ["5m", "bounded", "stopped", "1"]
    assert stopped[-1] == "-"


def test_the_latest_completed_none_run_is_the_reference(tmp_path, book, capsys):
    record(tmp_path, book, "none", iterations=2)
    record(tmp_path, book, "none", minutes=1, iterations=2, completed=1, status="failed")
    record(tmp_path, book, "5m", minutes=2)

    _, out, _ = report(tmp_path, capsys)

    assert [row[-1] for row in rows(out)] == ["1.00x", "-", "0.43x"]


def test_without_a_none_run_nothing_is_compared(tmp_path, book, capsys):
    record(tmp_path, book, "5m")

    _, out, _ = report(tmp_path, capsys)

    assert rows(out)[0][-1] == "-"


def test_files_that_are_not_experiments_are_skipped_with_a_warning(tmp_path, book, capsys):
    record(tmp_path, book, "none")
    (tmp_path / "data" / "notes.json").write_text("{}", encoding="utf-8")
    (tmp_path / "data" / "broken.json").write_text("{", encoding="utf-8")

    code, out, err = report(tmp_path, capsys)

    assert code == 0
    assert len(rows(out)) == 1
    assert "skipped broken.json" in err and "skipped notes.json" in err


def test_no_experiment_files_exits_1(tmp_path, capsys):
    (tmp_path / "data").mkdir()

    code, _, err = report(tmp_path, capsys)

    assert code == 1
    assert "no experiment files" in err


def test_the_data_folder_is_the_default(tmp_path, book, capsys, monkeypatch):
    record(tmp_path, book, "none")
    monkeypatch.chdir(tmp_path)

    assert main([]) == 0
    assert len(rows(capsys.readouterr().out)) == 1


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_explains_the_columns(capsys, flag):
    with pytest.raises(SystemExit) as exit_info:
        main([flag])

    assert exit_info.value.code == 0
    assert "vs none" in capsys.readouterr().out


def test_each_reply_limit_is_compared_with_the_none_run_of_the_same_reply_limit(
    tmp_path, book, capsys
):
    record(tmp_path, book, "none")
    record(tmp_path, book, "1h", minutes=1, reply_limit="unbounded")
    record(tmp_path, book, "1h", minutes=2)

    _, out, _ = report(tmp_path, capsys)

    assert "reply" in out.splitlines()[1].split()
    assert [(row[0], row[1], row[-1]) for row in rows(out)] == [
        ("none", "bounded", "1.00x"),
        ("1h", "bounded", "0.54x"),
        ("1h", "unbounded", "-"),
    ]


def test_schema_1_files_count_as_bounded(tmp_path, book, capsys):
    path = record(tmp_path, book, "none")
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["schema_version"] = 1
    del doc["environment"]["reply_limit"]
    path.write_text(json.dumps(doc), encoding="utf-8")

    _, out, err = report(tmp_path, capsys)

    assert err == ""
    assert rows(out)[0][:2] == ["none", "bounded"]


def test_idle_break_runs_form_their_own_group_with_the_variant_in_the_mode(
    tmp_path, book, capsys
):
    record(tmp_path, book, "1h")
    usage, cost = PER_ITERATION["1h"]
    for minutes, variant in enumerate(["compact", "no-break", "keep"], start=1):
        config = Config(api_key="sk-test", effort="low", cache_ttl="1h", iterations=2,
                        source_path=book, data_dir=tmp_path / "data")
        recorder = ExperimentRecorder.start(
            config, request_settings={}, started_at=T0 + timedelta(minutes=minutes),
            extra_environment={"idle_break": {"variant": variant, "break_after": 1}})
        recorder.add_iteration({"iteration": 1}, usage, cost)
        if variant == "compact":
            recorder.add_iteration({"iteration": 1, "kind": "compaction"}, usage, cost)
        recorder.add_iteration({"iteration": 2}, usage, cost)
        recorder.finish("completed")

    _, out, _ = report(tmp_path, capsys)

    assert "claude-opus-5-5 | effort low | chunk 1,024 chars | 2 iterations\n" in out
    assert ("claude-opus-5-5 | effort low | chunk 1,024 chars | 2 iterations"
            " | lunch break after turn 1") in out
    idle = [line.split() for line in out.split("lunch break after turn 1")[1].splitlines()
            if line.startswith("1h:")]
    assert [(row[0], row[3]) for row in idle] == [("1h:no-break", "2"), ("1h:keep", "2"),
                                                  ("1h:compact", "2")]
