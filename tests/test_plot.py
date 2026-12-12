import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from matplotlib.colors import to_rgb

from cache_demo.config import Config
from cache_demo.idle_projection import Assumptions, Baseline, project
from cache_demo.plot import (
    IDLE_BREAK_COLORS,
    Series,
    build_figure,
    build_figures,
    build_idle_break_figure,
    labels,
    load_series,
    main,
    style,
)
from cache_demo.pricing import Cost, TokenUsage
from cache_demo.recorder import ExperimentRecorder

T0 = datetime(2026, 12, 11, 9, 0, 0, tzinfo=timezone.utc)
OPUS, SONNET, HAIKU = "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"


def record(tmp_path, book, *, model=OPUS, effort="low", cache_ttl="none", costs=(0.01, 0.02),
           status="completed", minutes=0, run_id=None, reply_limit="bounded"):
    """An experiment file whose iterations cost `costs` (USD) one after the other."""
    config = Config(api_key="sk-test", model=model, effort=effort, cache_ttl=cache_ttl,
                    iterations=max(len(costs), 1), reply_limit=reply_limit, source_path=book,
                    data_dir=tmp_path / "data")
    recorder = ExperimentRecorder.start(config, request_settings={},
                                        started_at=T0 + timedelta(minutes=minutes), run_id=run_id)
    for number, usd in enumerate(costs, start=1):
        recorder.add_iteration({"iteration": number}, TokenUsage(input_tokens=100),
                               Cost(input=usd, no_cache_baseline=usd))
    recorder.finish(status)
    return recorder.path


def series(model=OPUS, effort="low", cache_ttl="none", status="completed", run_id="abc123",
           reply_limit="bounded"):
    return Series(model=model, effort=effort, cache_ttl=cache_ttl, reply_limit=reply_limit,
                  status=status,
                  started_at="2026-12-11T09:00:00Z",
                  experiment_id=f"20261211T090000Z_{model}_{effort}_{cache_ttl}_chunk1024_iter2_{run_id}",
                  iterations=(1, 2), cumulative_usd=(0.01, 0.03))


def legend(figure):
    return [text.get_text() for text in figure.axes[0].get_legend().get_texts()]


def luminance(color):
    red, green, blue = to_rgb(color)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


# Reading the files

def test_each_run_becomes_a_series_of_running_costs(tmp_path, book):
    record(tmp_path, book, effort="high", cache_ttl="1h", costs=(0.01, 0.02, 0.03))

    runs, skipped = load_series(tmp_path / "data")

    assert skipped == []
    [run] = runs
    assert (run.model, run.effort, run.cache_ttl, run.status) == (OPUS, "high", "1h", "completed")
    assert run.iterations == (1, 2, 3)
    assert run.cumulative_usd == pytest.approx((0.01, 0.03, 0.06))


def test_files_without_plottable_iterations_are_skipped_with_a_warning(tmp_path, book):
    record(tmp_path, book)
    record(tmp_path, book, cache_ttl="1h", costs=(), status="failed")
    (tmp_path / "data" / "notes.json").write_text("{}", encoding="utf-8")
    (tmp_path / "data" / "broken.json").write_text("{", encoding="utf-8")

    runs, skipped = load_series(tmp_path / "data")

    assert [run.cache_ttl for run in runs] == ["none"]
    assert len(skipped) == 3
    assert any("broken.json" in warning for warning in skipped)
    assert any("notes.json" in warning for warning in skipped)
    assert any("_1h_" in warning and "no iterations" in warning for warning in skipped)


# Legend labels

def test_labels_name_the_model_effort_and_cache_mode():
    assert labels([series(effort="high", cache_ttl="1h")]) == [f"{OPUS}_high_1h"]


def test_labels_flag_runs_that_did_not_complete():
    assert labels([series(status="stopped")]) == [f"{OPUS}_low_none (stopped)"]


def test_labels_add_the_run_id_when_two_runs_share_settings():
    runs = [series(run_id="aaaaaa"), series(run_id="bbbbbb"), series(cache_ttl="1h")]

    assert labels(runs) == [f"{OPUS}_low_none_aaaaaa", f"{OPUS}_low_none_bbbbbb", f"{OPUS}_low_1h"]


# Line styles and colors

def test_each_cache_mode_has_its_own_line_style_and_keeps_the_color():
    styles = [style(series(cache_ttl=mode)) for mode in ("none", "5m", "1h", "miss")]

    assert len({color for color, _ in styles}) == 1
    assert len({str(linestyle) for _, linestyle in styles}) == 4


def test_each_model_has_its_own_color():
    colors = {style(series(model=model))[0] for model in (OPUS, SONNET, HAIKU)}

    assert len(colors) == 3


@pytest.mark.parametrize("model", [OPUS, SONNET, HAIKU])
def test_higher_effort_is_drawn_darker(model):
    shades = [luminance(style(series(model=model, effort=effort))[0])
              for effort in ("low", "medium", "high", "xhigh", "max")]

    assert shades == sorted(shades, reverse=True)
    assert len(set(shades)) == 5


def test_other_model_families_are_drawn_in_gray():
    red, green, blue = to_rgb(style(series(model="claude-fable-5-2"))[0])

    assert red == green == blue


# Figures

def test_the_legend_lists_runs_by_model_then_effort_then_cache_mode():
    runs = [series(model=HAIKU, effort="medium"), series(effort="high", cache_ttl="1h"),
            series(effort="medium", cache_ttl="miss"), series(effort="medium"),
            series(model=SONNET, effort="medium")]

    figure = build_figure(runs, "title")

    assert legend(figure) == [f"{OPUS}_medium_none", f"{OPUS}_medium_miss", f"{OPUS}_high_1h",
                              f"{SONNET}_medium_none", f"{HAIKU}_medium_none"]


def test_cost_is_drawn_on_a_log_axis():
    figure = build_figure([series()], "Running cost")

    assert figure.axes[0].get_yscale() == "log"
    assert figure.axes[0].get_title(loc="left") == "Running cost"


def test_the_iteration_axis_runs_from_the_first_to_the_last_iteration():
    axes = build_figure([series()], "Running cost").axes[0]

    assert axes.get_xlim() == (1, 2)
    assert list(axes.get_xticks()) == [1, 2]


def test_one_figure_per_effort_and_one_with_every_run():
    runs = [series(effort="max"), series(effort="low"), series(effort="low", cache_ttl="1h")]

    figures = build_figures(runs)

    assert list(figures) == ["cumulative_cost_low", "cumulative_cost_max", "cumulative_cost_all"]
    assert legend(figures["cumulative_cost_low"]) == [f"{OPUS}_low_none", f"{OPUS}_low_1h"]
    assert legend(figures["cumulative_cost_max"]) == [f"{OPUS}_max_none"]
    assert len(legend(figures["cumulative_cost_all"])) == 3


def test_a_run_has_the_same_color_in_its_effort_figure_and_in_the_all_runs_figure():
    runs = [series(effort="max"), series(model=SONNET, effort="max"), series(effort="low")]

    figures = build_figures(runs)

    def colors(figure):
        return {line.get_label(): line.get_color() for line in figure.axes[0].get_lines()}

    every_run = colors(figures["cumulative_cost_all"])
    for name, color in colors(figures["cumulative_cost_max"]).items():
        assert every_run[name] == color


# Command line

def test_writes_one_png_per_effort_and_one_for_all_runs(tmp_path, book, capsys):
    record(tmp_path, book, effort="low")
    record(tmp_path, book, effort="high", cache_ttl="1h", minutes=1)
    out = tmp_path / "graphs" / "images"

    code = main([str(tmp_path / "data"), "--out", str(out)])

    assert code == 0
    names = sorted(path.name for path in out.iterdir())
    assert names == ["cumulative_cost_all.png", "cumulative_cost_high.png",
                     "cumulative_cost_low.png"]
    assert all(path.read_bytes().startswith(b"\x89PNG") for path in out.iterdir())
    printed = capsys.readouterr().out
    assert all(name in printed for name in names)


def test_data_and_images_are_the_default_folders(tmp_path, book, monkeypatch):
    record(tmp_path, book)
    monkeypatch.chdir(tmp_path)

    assert main([]) == 0
    assert sorted(path.name for path in (tmp_path / "images").iterdir()) == [
        "cumulative_cost_all.png", "cumulative_cost_low.png"]


def test_no_experiment_files_exits_1(tmp_path, capsys):
    (tmp_path / "data").mkdir()

    code = main([str(tmp_path / "data"), "--out", str(tmp_path / "images")])

    assert code == 1
    assert "no experiment files" in capsys.readouterr().err
    assert not (tmp_path / "images").exists()


def test_skipped_files_are_reported_on_stderr(tmp_path, book, capsys):
    record(tmp_path, book)
    (tmp_path / "data" / "notes.json").write_text("{}", encoding="utf-8")

    code = main([str(tmp_path / "data"), "--out", str(tmp_path / "images")])

    assert code == 0
    assert "skipped notes.json" in capsys.readouterr().err


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_names_the_output_folder(capsys, flag):
    with pytest.raises(SystemExit) as exit_info:
        main([flag])

    assert exit_info.value.code == 0
    assert "images" in capsys.readouterr().out


# Reply limits

def test_the_reply_limit_is_read_from_the_file(tmp_path, book):
    record(tmp_path, book, cache_ttl="1h", reply_limit="unbounded")

    [run] = load_series(tmp_path / "data")[0]

    assert run.reply_limit == "unbounded"


def test_schema_1_files_are_read_as_bounded(tmp_path, book):
    path = record(tmp_path, book)
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["schema_version"] = 1
    del doc["environment"]["reply_limit"]
    path.write_text(json.dumps(doc), encoding="utf-8")

    runs, skipped = load_series(tmp_path / "data")

    assert skipped == []
    assert runs[0].reply_limit == "bounded"


def test_labels_mark_unbounded_runs_and_leave_bounded_ones_unchanged():
    runs = [series(cache_ttl="1h"), series(cache_ttl="1h", reply_limit="unbounded")]

    assert labels(runs) == [f"{OPUS}_low_1h", f"{OPUS}_low_1h_unbounded"]


def test_unbounded_runs_are_drawn_with_markers():
    figure = build_figure(
        [series(cache_ttl="1h"), series(cache_ttl="1h", reply_limit="unbounded")], "Runs"
    )

    markers = {line.get_label(): line.get_marker() for line in figure.axes[0].get_lines()}
    assert markers == {f"{OPUS}_low_1h": "None", f"{OPUS}_low_1h_unbounded": "o"}


# Coloring by reply limit

BLUE, RED = "#257de0", "#ec4647"


@pytest.mark.parametrize("model", [OPUS, SONNET, HAIKU, "claude-fable-5-2"])
@pytest.mark.parametrize("effort", ["low", "max"])
def test_color_by_reply_limit_draws_bounded_blue_and_unbounded_red(model, effort):
    def color(reply_limit):
        run = series(model=model, effort=effort, cache_ttl="1h", reply_limit=reply_limit)
        return style(run, color_by="reply-limit")[0]

    assert (color("bounded"), color("unbounded")) == (BLUE, RED)


def test_color_by_reply_limit_keeps_the_cache_mode_line_styles():
    styles = [style(series(cache_ttl=mode), color_by="reply-limit")
              for mode in ("none", "5m", "1h", "miss")]

    assert [linestyle for _, linestyle in styles] == ["-", "-.", "--", ":"]


def test_color_by_model_is_the_default():
    run = series(cache_ttl="1h", reply_limit="unbounded")

    assert style(run) == style(run, color_by="model") != style(run, color_by="reply-limit")


def test_figures_colored_by_reply_limit_draw_every_line_blue_or_red():
    runs = [series(cache_ttl="1h"), series(cache_ttl="1h", reply_limit="unbounded")]

    figures = build_figures(runs, color_by="reply-limit")

    for figure in figures.values():
        colors = {line.get_label(): line.get_color() for line in figure.axes[0].get_lines()}
        assert colors == {f"{OPUS}_low_1h": BLUE, f"{OPUS}_low_1h_unbounded": RED}


def test_color_by_reply_limit_on_the_command_line(tmp_path, book):
    record(tmp_path, book, cache_ttl="1h")
    record(tmp_path, book, cache_ttl="1h", reply_limit="unbounded", minutes=1)
    out = tmp_path / "images"

    code = main([str(tmp_path / "data"), "--out", str(out), "--color-by", "reply-limit"])

    assert code == 0
    assert sorted(path.name for path in out.iterdir()) == [
        "cumulative_cost_all.png", "cumulative_cost_low.png"]


def test_an_unknown_color_by_is_a_usage_error(tmp_path, capsys):
    with pytest.raises(SystemExit) as exit_info:
        main([str(tmp_path), "--color-by", "effort"])

    assert exit_info.value.code == 2
    assert "--color-by" in capsys.readouterr().err


def test_help_explains_color_by(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])

    help_text = capsys.readouterr().out
    assert "--color-by" in help_text
    assert "reply-limit" in help_text


# The idle-break projection

def idle_projections(turns=6, break_after=3, measured=6):
    """Projections of a small chained run with `measured` turns."""
    usages, cached = [], 0
    for number in range(1, measured + 1):
        written = 1000 if number == 1 else 500
        usages.append(TokenUsage(input_tokens=4, cache_write_1h_tokens=written,
                                 cache_read_tokens=cached, output_tokens=100))
        cached += written
    baseline = Baseline(path=Path("base.json"), model=OPUS, effort="xhigh", cache_ttl="1h",
                        chunk_size=12000, reply_limit="bounded", turns=tuple(usages))
    return project(baseline, Assumptions(turns=turns, break_after=break_after))


def idle_figure(**options):
    return build_idle_break_figure(idle_projections(**options), title="T", subtitle="S")


def lines_by_label(axes):
    return {line.get_label(): line for line in axes.get_lines()
            if not line.get_label().startswith("_")}


def texts(figure):
    return [t.get_text() for axes in figure.axes for t in axes.texts]


def test_the_top_panel_shows_each_request_cost_with_the_compaction_between_turns():
    projections = idle_projections()
    figure = build_idle_break_figure(projections, title="T", subtitle="S")

    top, bottom = figure.axes
    lines = lines_by_label(top)
    assert list(lines) == ["no-break", "keep", "compact"]
    compact = projections["compact"]
    assert list(lines["compact"].get_xdata()) == [1, 2, 3, 3.5, 4, 5, 6]
    assert list(lines["compact"].get_ydata()) == pytest.approx(
        [r.cost.total for r in compact.requests])
    assert list(lines["keep"].get_xdata()) == [1, 2, 3, 4, 5, 6]


def test_the_bottom_panel_shows_the_running_cost_and_names_each_line_at_its_end():
    projections = idle_projections()
    figure = build_idle_break_figure(projections, title="T", subtitle="S")

    bottom = figure.axes[1]
    for variant, line in lines_by_label(bottom).items():
        costs = [r.cost.total for r in projections[variant].requests]
        assert list(line.get_ydata()) == pytest.approx(
            [sum(costs[: n + 1]) for n in range(len(costs))])
        assert f"{variant} ${projections[variant].cost.total:.2f}" in texts(figure)


def test_the_break_is_marked_where_the_cache_expires():
    figure = idle_figure(break_after=3)

    assert "lunch: cache expires" in texts(figure)
    for axes in figure.axes:
        assert any(list(line.get_xdata()) == [3.5, 3.5] for line in axes.get_lines())


def test_extrapolated_turns_are_marked_only_when_there_are_some():
    assert "extrapolated" in texts(idle_figure(turns=8, measured=6))
    assert "extrapolated" not in texts(idle_figure(turns=6, measured=6))


def test_each_variant_has_its_own_color_and_the_reference_is_dashed():
    lines = lines_by_label(idle_figure().axes[0])

    assert {name: line.get_color() for name, line in lines.items()} == IDLE_BREAK_COLORS
    assert IDLE_BREAK_COLORS == {"no-break": "#257de0", "keep": "#ec4647", "compact": "#008a17"}
    assert lines["no-break"].get_linestyle() == "--"
    assert lines["keep"].get_linestyle() == lines["compact"].get_linestyle() == "-"


def test_the_title_and_subtitle_are_drawn():
    figure = idle_figure()

    assert {"T", "S"} <= {t.get_text() for t in figure.texts}


def test_a_long_subtitle_wraps_to_stay_inside_the_figure():
    figure = build_idle_break_figure(idle_projections(), title="T", subtitle="word " * 80)

    [subtitle] = [t.get_text() for t in figure.texts if t.get_text().startswith("word")]
    assert all(len(line) <= 140 for line in subtitle.splitlines())
    assert len(subtitle.splitlines()) > 1


def test_idle_break_runs_are_labeled_with_their_variant_and_the_compaction_sits_between_turns(
    tmp_path, book
):
    config = Config(api_key="sk-test", model=OPUS, effort="xhigh", cache_ttl="1h", iterations=2,
                    source_path=book, data_dir=tmp_path / "data")
    recorder = ExperimentRecorder.start(
        config, request_settings={}, started_at=T0,
        extra_environment={"idle_break": {"variant": "compact", "break_after": 1}})
    for record_ in ({"iteration": 1}, {"iteration": 1, "kind": "compaction"}, {"iteration": 2}):
        recorder.add_iteration(record_, TokenUsage(input_tokens=100),
                               Cost(input=0.01, no_cache_baseline=0.01))
    recorder.finish("completed")

    [run], _ = load_series(tmp_path / "data")

    assert run.iterations == (1, 1.5, 2)
    assert run.settings == f"{OPUS}_xhigh_1h_compact"
