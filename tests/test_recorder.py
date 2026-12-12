import hashlib
import json
from datetime import datetime, timezone

import pytest

from cache_demo.cache_modes import HISTORY_POLICY, SYSTEM_PROMPT_TEMPLATE, SYSTEM_PROMPT_TEMPLATES
from cache_demo.config import Config
from cache_demo.pricing import Cost, TokenUsage
from cache_demo.recorder import ExperimentRecorder

STARTED = datetime(2026, 12, 11, 12, 34, 56, tzinfo=timezone.utc)
SETTINGS = {"max_tokens": 16000, "thinking": {"type": "adaptive"}}


@pytest.fixture
def config(tmp_path):
    source = tmp_path / "book.txt"
    source.write_text("Down the Rabbit-Hole.\n", encoding="utf-8")
    return Config(api_key="sk-test", source_path=source, data_dir=tmp_path / "data")


def start(config, **overrides):
    return ExperimentRecorder.start(
        config, started_at=STARTED, run_id="a3f9c2", request_settings=SETTINGS, **overrides
    )


def load(recorder):
    return json.loads(recorder.path.read_text(encoding="utf-8"))


def test_starting_writes_a_self_contained_file_describing_the_environment(config):
    recorder = start(config)

    doc = load(recorder)
    assert doc["schema_version"] == 3
    assert doc["status"] == "running"
    assert doc["started_at"] == "2026-12-11T12:34:56Z"
    assert doc["iterations"] == []
    env = doc["environment"]
    assert (env["model"], env["effort"], env["chunk_size"], env["cache_ttl"]) == (
        "claude-opus-5-5", "low", 1024, "5m"
    )
    assert env["chunk_unit"] == "characters"
    assert env["iterations_requested"] == 10
    assert env["cache_mode_explanation"]
    assert env["max_tokens"] == 16000 and env["thinking"] == {"type": "adaptive"}
    assert env["source_file"] == "book.txt"
    assert env["source_chars"] == 22
    assert env["source_sha256"] == hashlib.sha256(b"Down the Rabbit-Hole.\n").hexdigest()
    assert env["reply_limit"] == "bounded"
    assert env["system_prompt_template"] == SYSTEM_PROMPT_TEMPLATE
    assert env["history_policy"] == HISTORY_POLICY
    for name in ("cache_demo_version", "anthropic_sdk_version", "python_version", "platform"):
        assert env[name]
    for fact in ("claude-opus-5-5", "effort=low", "cache_ttl=5m", "reply_limit=bounded",
                 "chunk_size=1024"):
        assert fact in doc["description"]


def test_the_price_row_used_is_stored_in_the_file(config):
    pricing = load(start(config))["pricing"]

    assert (pricing["input"], pricing["cache_write_5m"], pricing["cache_write_1h"],
            pricing["cache_read"], pricing["output"]) == (4, 5, 8, 0.2, 20)
    assert pricing["unit"] == "USD per million tokens"
    assert pricing["min_cacheable_tokens"] == 512
    assert pricing["long_prompt"] is None
    assert pricing["source"].startswith("https://") and pricing["as_of"] == "2026-12-11"


def test_haiku_5_5_files_also_store_the_long_prompt_tier(tmp_path, config):
    haiku = Config(api_key="sk-test", model="claude-haiku-5-5", source_path=config.source_path,
                   data_dir=config.data_dir)

    long_prompt = load(start(haiku))["pricing"]["long_prompt"]

    assert long_prompt["above_prompt_tokens"] == 100_000
    assert long_prompt["input"] == 0.5


def test_the_file_name_identifies_the_experiment(config):
    recorder = start(config)

    assert recorder.path == (
        config.data_dir
        / "20261211T123456Z_claude-opus-5-5_low_5m_bounded_chunk1024_iter10_a3f9c2.json"
    )
    assert load(recorder)["experiment_id"] == recorder.path.stem


def test_each_iteration_is_saved_immediately_with_cumulative_session_totals(config):
    recorder = start(config)

    recorder.add_iteration(
        {"iteration": 1},
        TokenUsage(input_tokens=400, output_tokens=50),
        Cost(input=0.0016, output=0.001, no_cache_baseline=0.0026),
    )
    after_first = load(recorder)
    returned = recorder.add_iteration(
        {"iteration": 2},
        TokenUsage(input_tokens=100, cache_write_5m_tokens=300, cache_read_tokens=600,
                   output_tokens=40),
        Cost(input=0.0004, cache_write_5m=0.0015, cache_read=0.00012, output=0.0008,
             no_cache_baseline=0.0048),
    )
    after_second = load(recorder)

    assert [it["iteration"] for it in after_first["iterations"]] == [1]
    first, second = after_second["iterations"]
    assert returned == second
    assert first["usage"]["prompt_tokens"] == 400
    assert second["usage"] == {
        "input_tokens": 100, "cache_write_5m_tokens": 300, "cache_write_1h_tokens": 0,
        "cache_read_tokens": 600, "output_tokens": 40, "cache_write_tokens": 300,
        "prompt_tokens": 1000,
    }
    assert second["cache_hit_ratio"] == pytest.approx(0.6)
    assert second["cost_usd"]["total"] == pytest.approx(0.00282)
    totals = second["session_totals"]
    assert totals["tokens"]["prompt_tokens"] == 1400
    assert totals["tokens"]["output_tokens"] == 90
    assert totals["cost_usd"]["total"] == pytest.approx(0.00542)
    assert totals["cost_usd"]["no_cache_baseline"] == pytest.approx(0.0074)


def test_the_summary_reports_totals_savings_and_hit_ratio(config):
    recorder = start(config)
    recorder.add_iteration({"iteration": 1}, TokenUsage(input_tokens=700, cache_read_tokens=300),
                           Cost(input=0.006, cache_read=0.002, no_cache_baseline=0.010))

    summary = load(recorder)["summary"]

    assert recorder.summary == summary
    assert summary["iterations_completed"] == 1
    assert summary["tokens"]["prompt_tokens"] == 1000
    assert summary["cache_hit_ratio"] == pytest.approx(0.3)
    assert summary["cost_usd"]["total"] == pytest.approx(0.008)
    assert summary["cost_usd"]["saved_vs_no_cache"] == pytest.approx(0.002)
    assert summary["cost_usd"]["saved_pct"] == pytest.approx(20.0)


def test_finishing_records_the_status_reason_and_time(config):
    recorder = start(config)

    recorder.finish("stopped", "refusal (cyber)",
                    finished_at=datetime(2026, 12, 11, 12, 40, 0, tzinfo=timezone.utc))

    doc = load(recorder)
    assert (doc["status"], doc["status_reason"], doc["finished_at"]) == (
        "stopped", "refusal (cyber)", "2026-12-11T12:40:00Z"
    )


def test_an_unknown_status_is_rejected(config):
    recorder = start(config)

    with pytest.raises(ValueError):
        recorder.finish("done")


def test_no_temporary_file_is_left_next_to_the_experiment_file(config):
    recorder = start(config)
    recorder.add_iteration({"iteration": 1}, TokenUsage(input_tokens=1), Cost(input=0.1))
    recorder.finish("completed")

    assert [p.name for p in config.data_dir.iterdir()] == [recorder.path.name]


def test_an_unbounded_run_records_its_reply_limit_and_prompt(config):
    unbounded = Config(api_key="sk-test", reply_limit="unbounded", source_path=config.source_path,
                       data_dir=config.data_dir)

    recorder = start(unbounded)

    doc = load(recorder)
    assert doc["environment"]["reply_limit"] == "unbounded"
    assert doc["environment"]["system_prompt_template"] == SYSTEM_PROMPT_TEMPLATES["unbounded"]
    assert "reply_limit=unbounded" in doc["description"]
    assert "_5m_unbounded_chunk1024_" in recorder.path.name


def test_every_entry_has_a_kind_and_only_turns_count_as_iterations(config):
    recorder = start(config)
    usage = TokenUsage(input_tokens=100)

    recorder.add_iteration({"iteration": 1}, usage, Cost(input=0.001))
    recorder.add_iteration({"iteration": 1, "kind": "compaction"}, usage, Cost(input=0.002))
    recorder.add_iteration({"iteration": 2, "kind": "turn"}, usage, Cost(input=0.004))

    doc = load(recorder)
    assert [entry["kind"] for entry in doc["iterations"]] == ["turn", "compaction", "turn"]
    assert doc["summary"]["iterations_completed"] == 2
    assert doc["summary"]["requests"] == 3
    assert doc["summary"]["cost_usd"]["total"] == pytest.approx(0.007)


def test_a_driver_can_add_an_environment_block_a_name_tag_and_a_note(config):
    recorder = start(config, extra_environment={"idle_break": {"variant": "keep"}},
                     tag="idle-keep-b25", note="The cache expires after turn 25.")

    doc = load(recorder)
    assert doc["environment"]["idle_break"] == {"variant": "keep"}
    assert doc["experiment_id"].endswith("_iter10_idle-keep-b25_a3f9c2")
    assert doc["description"].endswith(" The cache expires after turn 25.")
