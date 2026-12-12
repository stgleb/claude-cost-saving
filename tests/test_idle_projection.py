import json
from importlib.metadata import entry_points

import pytest

from cache_demo.config import Config
from cache_demo.idle_projection import (
    COMPACTION_PROMPT_TOKENS,
    VARIANTS,
    Assumptions,
    BaselineError,
    Projection,
    Request,
    break_even_summary_tokens,
    format_variants,
    load_baseline,
    main,
    project,
)
from cache_demo.pricing import PRICING, Cost, TokenUsage, compute_cost
from cache_demo.recorder import ExperimentRecorder

OPUS = "claude-opus-5-5"


def chain(turns, *, first=1000, growth=500, output=100, uncached=4, ttl="1h"):
    """Usage of a cached run whose cache chain never breaks: turn 1 writes `first` tokens,
    every later turn reads everything before it and writes `growth` more."""
    usages, cached = [], 0
    for number in range(1, turns + 1):
        written = first if number == 1 else growth
        usages.append(write(TokenUsage(input_tokens=uncached, cache_read_tokens=cached,
                                       output_tokens=output), written, ttl))
        cached += written
    return usages


def write(usage, tokens, ttl="1h"):
    field = "cache_write_1h_tokens" if ttl == "1h" else "cache_write_5m_tokens"
    return TokenUsage(**{**usage.__dict__, field: tokens})


def baseline_file(tmp_path, book, usages, *, cache_ttl="1h", status="completed", model=OPUS,
                  effort="xhigh", chunk_size=12000):
    config = Config(api_key="sk-test", model=model, effort=effort, cache_ttl=cache_ttl,
                    chunk_size=chunk_size, iterations=len(usages), source_path=book,
                    data_dir=tmp_path / "data")
    recorder = ExperimentRecorder.start(config, request_settings={}, run_id="base01")
    for number, usage in enumerate(usages, start=1):
        recorder.add_iteration({"iteration": number}, usage, compute_cost(PRICING[model], usage))
    recorder.finish(status)
    return recorder.path


def turns(projection):
    return [r for r in projection.requests if r.kind == "turn"]


# Reading the baseline

def test_the_baseline_gives_settings_and_the_usage_of_every_turn(tmp_path, book):
    usages = chain(3)
    path = baseline_file(tmp_path, book, usages)

    baseline = load_baseline(path)

    assert (baseline.model, baseline.effort, baseline.cache_ttl, baseline.chunk_size) == (
        OPUS, "xhigh", "1h", 12000)
    assert baseline.turns == tuple(usages)


@pytest.mark.parametrize("cache_ttl", ["none", "miss"])
def test_a_baseline_without_a_cache_chain_is_rejected(tmp_path, book, cache_ttl):
    path = baseline_file(tmp_path, book, chain(3), cache_ttl=cache_ttl)

    with pytest.raises(BaselineError, match="5m or 1h"):
        load_baseline(path)


def test_an_unfinished_baseline_is_rejected(tmp_path, book):
    path = baseline_file(tmp_path, book, chain(3), status="stopped")

    with pytest.raises(BaselineError, match="completed"):
        load_baseline(path)


def test_a_baseline_with_a_cache_miss_is_rejected(tmp_path, book):
    usages = chain(4)
    usages[2] = TokenUsage(input_tokens=4, cache_write_1h_tokens=2000, output_tokens=100)
    path = baseline_file(tmp_path, book, usages)

    with pytest.raises(BaselineError, match="turn 3"):
        load_baseline(path)


def test_a_baseline_needs_two_turns_to_measure_growth(tmp_path, book):
    path = baseline_file(tmp_path, book, chain(1))

    with pytest.raises(BaselineError, match="at least 2"):
        load_baseline(path)


def test_a_file_that_is_not_an_experiment_is_rejected(tmp_path):
    path = tmp_path / "other.json"
    path.write_text(json.dumps({"hello": "world"}))

    with pytest.raises(BaselineError, match="not a readable experiment file"):
        load_baseline(path)


# The three variants

def test_no_break_repeats_the_baseline_turn_for_turn(tmp_path, book):
    usages = chain(6)
    baseline = load_baseline(baseline_file(tmp_path, book, usages))

    no_break = project(baseline, Assumptions(turns=6, break_after=3))["no-break"]

    assert [r.usage for r in no_break.requests] == usages
    assert [r.cost for r in no_break.requests] == [compute_cost(PRICING[OPUS], u) for u in usages]
    assert not any(r.extrapolated for r in no_break.requests)


def test_turns_past_the_baseline_continue_its_average_growth(tmp_path, book):
    usages = chain(3, first=1000, growth=500, output=100)
    usages[2] = write(TokenUsage(input_tokens=4, cache_read_tokens=1500, output_tokens=400), 700)
    baseline = load_baseline(baseline_file(tmp_path, book, usages))

    no_break = project(baseline, Assumptions(turns=5, break_after=2))["no-break"]

    fourth, fifth = no_break.requests[3:]
    assert fourth.extrapolated and fifth.extrapolated
    # Mean write of turns 2..3 = 600; mean output of turns 1..3 = 200.
    assert fourth.usage == write(TokenUsage(input_tokens=4, cache_read_tokens=2200,
                                            output_tokens=200), 600)
    assert fifth.usage == write(TokenUsage(input_tokens=4, cache_read_tokens=2800,
                                           output_tokens=200), 600)


def test_keep_rewrites_the_whole_prompt_after_the_break(tmp_path, book):
    usages = chain(6)
    baseline = load_baseline(baseline_file(tmp_path, book, usages))

    projections = project(baseline, Assumptions(turns=6, break_after=3))
    keep, no_break = projections["keep"], projections["no-break"]

    after_lunch = keep.requests[3]
    assert after_lunch.turn == 4
    assert after_lunch.usage == write(TokenUsage(input_tokens=4, output_tokens=100), 2500)
    assert [r.usage for r in keep.requests[:3]] == usages[:3]
    assert [r.usage for r in keep.requests[4:]] == usages[4:]
    assert keep.cost.total - no_break.cost.total == pytest.approx(2000 * (8 - 0.20) / 1e6)


def test_compact_summarizes_the_warm_cache_before_the_break(tmp_path, book):
    usages = chain(6)
    baseline = load_baseline(baseline_file(tmp_path, book, usages))

    compact = project(baseline, Assumptions(turns=6, break_after=3, summary_tokens=300,
                                            thinking_tokens=700))["compact"]

    assert [r.usage for r in compact.requests[:3]] == usages[:3]
    compaction = compact.requests[3]
    assert (compaction.kind, compaction.turn) == ("compaction", 3)
    # Turn 3 cached 2,000 tokens; the compaction request reads them all.
    assert compaction.usage == write(
        TokenUsage(input_tokens=4, cache_read_tokens=2000, output_tokens=1000),
        COMPACTION_PROMPT_TOKENS)


def test_after_compaction_the_session_restarts_from_the_summary(tmp_path, book):
    usages = chain(6, first=1000, growth=500)
    baseline = load_baseline(baseline_file(tmp_path, book, usages))

    compact = project(baseline, Assumptions(turns=6, break_after=3, summary_tokens=300))["compact"]

    fourth, fifth, sixth = turns(compact)[3:]
    # The first prompt (system prompt and one passage, 1,004 tokens) plus the summary,
    # all written again because the cache expired.
    assert fourth.usage == write(TokenUsage(input_tokens=4, output_tokens=100), 1000 + 300)
    assert fifth.usage == write(TokenUsage(input_tokens=4, cache_read_tokens=1300,
                                           output_tokens=100), 500)
    assert sixth.usage == write(TokenUsage(input_tokens=4, cache_read_tokens=1800,
                                           output_tokens=100), 500)


def test_writes_are_priced_at_the_baseline_ttl(tmp_path, book):
    baseline = load_baseline(baseline_file(tmp_path, book, chain(4, ttl="5m"), cache_ttl="5m"))

    for projection in project(baseline, Assumptions(turns=4, break_after=2)).values():
        assert all(r.usage.cache_write_1h_tokens == 0 for r in projection.requests)


def test_costs_split_into_before_at_and_after_the_break(tmp_path, book):
    baseline = load_baseline(baseline_file(tmp_path, book, chain(6)))

    compact = project(baseline, Assumptions(turns=6, break_after=3))["compact"]

    before, at_break, after = compact.segments()
    costs = [r.cost for r in compact.requests]
    assert before == sum(costs[:3], Cost())
    assert at_break == costs[3] + costs[4]  # the compaction request and turn 4
    assert after == sum(costs[5:], Cost())
    assert compact.cost == sum(costs, Cost())


@pytest.mark.parametrize("break_after", [0, 6, 7])
def test_the_break_must_fall_inside_the_session(tmp_path, book, break_after):
    baseline = load_baseline(baseline_file(tmp_path, book, chain(6)))

    with pytest.raises(ValueError, match="break"):
        project(baseline, Assumptions(turns=6, break_after=break_after))


# Break-even

def test_compaction_pays_while_the_summary_stays_under_the_break_even_size(tmp_path, book):
    baseline = load_baseline(baseline_file(tmp_path, book, chain(10, first=1000, growth=2000)))
    assumptions = Assumptions(turns=10, break_after=5, thinking_tokens=500)

    limit = break_even_summary_tokens(baseline, assumptions)

    def compact_total(summary):
        options = Assumptions(turns=10, break_after=5, summary_tokens=summary, thinking_tokens=500)
        return project(baseline, options)["compact"].cost.total

    keep_total = project(baseline, assumptions)["keep"].cost.total
    assert limit is not None and limit > 0
    assert compact_total(limit) <= keep_total < compact_total(limit + 1)


def test_no_break_even_when_compaction_never_pays(tmp_path, book):
    baseline = load_baseline(baseline_file(tmp_path, book, chain(4, growth=100)))

    assert break_even_summary_tokens(
        baseline, Assumptions(turns=4, break_after=2, thinking_tokens=100_000)) is None


# The command

def rows(out):
    """Table rows by variant name, split into cells."""
    return {line.split()[0]: line.split() for line in out.splitlines()
            if line.split() and line.split()[0] in ("no-break", "keep", "compact")}


def test_the_command_is_installed():
    [command] = [ep for ep in entry_points(group="console_scripts")
                 if ep.name == "cache-demo-idle-projection"]

    assert command.value == "cache_demo.idle_projection:main"


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_explains_the_variants_and_that_it_is_free(capsys, flag):
    with pytest.raises(SystemExit) as exit_info:
        main([flag])

    assert exit_info.value.code == 0
    out = capsys.readouterr().out
    for text in ("no-break", "keep", "compact", "no API calls", "--summary-tokens",
                 "--thinking-tokens", "--break-after", "--turns", "afe79b"):
        assert text in out


def test_the_table_shows_each_variant_and_its_total(tmp_path, book, capsys):
    path = baseline_file(tmp_path, book, chain(6))

    assert main([str(path), "--turns", "6", "--break-after", "3"]) == 0

    out = capsys.readouterr().out
    expected = project(load_baseline(path), Assumptions(turns=6, break_after=3))
    table = rows(out)
    assert list(table) == ["no-break", "keep", "compact"]
    for variant, projection in expected.items():
        assert table[variant][1] == str(len(projection.requests))
        assert f"{projection.cost.total:.4f}" in table[variant]
    assert table["no-break"][-1] == "1.00x"


def test_the_summary_lines_give_the_lunch_cost_the_saving_and_the_break_even(
    tmp_path, book, capsys
):
    path = baseline_file(tmp_path, book, chain(10, first=1000, growth=2000))
    assumptions = Assumptions(turns=10, break_after=5, summary_tokens=200, thinking_tokens=500)

    main([str(path), "--turns", "10", "--break-after", "5", "--summary-tokens", "200",
          "--thinking-tokens", "500"])

    out = capsys.readouterr().out
    baseline = load_baseline(path)
    variants = project(baseline, assumptions)
    no_break, keep, compact = (variants[v].cost.total for v in VARIANTS)
    assert f"${keep - no_break:.4f} more than no break" in out
    assert f"saves ${keep - compact:.4f} ({(keep - compact) / keep:.0%})" in out
    assert f"{break_even_summary_tokens(baseline, assumptions):,} tokens" in out


def test_the_header_states_the_assumptions_and_the_extrapolated_turns(tmp_path, book, capsys):
    path = baseline_file(tmp_path, book, chain(4))

    main([str(path), "--turns", "7", "--break-after", "2", "--summary-tokens", "1234",
          "--thinking-tokens", "5678"])

    out = capsys.readouterr().out
    assert "4 measured turns; turns 5-7 extrapolated" in out
    assert "summary 1,234 tokens" in out
    assert "thinking 5,678 tokens" in out
    assert "expires after turn 2" in out


def test_a_bad_baseline_exits_2_with_the_reason(tmp_path, book, capsys):
    path = baseline_file(tmp_path, book, chain(3), cache_ttl="none")

    assert main([str(path)]) == 2

    assert "5m or 1h" in capsys.readouterr().err


@pytest.mark.parametrize("args", [["--turns", "6", "--break-after", "6"],
                                  ["--turns", "6", "--break-after", "0"]])
def test_a_break_outside_the_session_exits_2(tmp_path, book, capsys, args):
    path = baseline_file(tmp_path, book, chain(6))

    assert main([str(path), *args]) == 2

    assert "break" in capsys.readouterr().err


def test_a_negative_summary_is_a_usage_error(tmp_path, book):
    path = baseline_file(tmp_path, book, chain(6))

    with pytest.raises(SystemExit) as exit_info:
        main([str(path), "--summary-tokens", "-1"])

    assert exit_info.value.code == 2


@pytest.fixture(autouse=True)
def in_tmp(monkeypatch, tmp_path):
    """Graphs land in tmp_path/images, never in the repository."""
    monkeypatch.chdir(tmp_path)


def test_the_chart_is_saved_under_a_name_that_holds_the_settings(tmp_path, book, capsys):
    path = baseline_file(tmp_path, book, chain(6))

    main([str(path), "--turns", "6", "--break-after", "3", "--out", str(tmp_path / "graphs")])

    png = tmp_path / "graphs" / "idle_break_projection_claude-opus-5-5_xhigh_1h_chunk12000_turns6_break3.png"
    assert png.read_bytes().startswith(b"\x89PNG")
    assert str(png) in capsys.readouterr().out


def test_the_chart_goes_to_images_by_default(tmp_path, book):
    path = baseline_file(tmp_path, book, chain(6))

    main([str(path), "--turns", "6", "--break-after", "3"])

    assert len(list((tmp_path / "images").glob("idle_break_projection_*.png"))) == 1


def test_nothing_is_saved_when_the_baseline_is_unusable(tmp_path, book):
    path = baseline_file(tmp_path, book, chain(3), cache_ttl="none")

    main([str(path)])

    assert not (tmp_path / "images").exists()


def test_the_conclusions_say_less_and_more_instead_of_negative_amounts():
    def variant(name, usd):
        return Projection(name, 1, (Request("turn", 1, TokenUsage(), Cost(output=usd)),))

    text = format_variants({"no-break": variant("no-break", 0.10), "keep": variant("keep", 0.08),
                            "compact": variant("compact", 0.12)})

    assert "lunch without compacting costs $0.0200 less than no break (-20%)" in text
    assert "compacting before lunch costs $0.0400 (50%) more than keeping the history" in text
