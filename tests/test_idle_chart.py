from pathlib import Path

import pytest

from cache_demo.idle_chart import IDLE_BREAK_COLORS, build_idle_break_figure
from cache_demo.idle_projection import Assumptions, Baseline, project
from cache_demo.pricing import TokenUsage

OPUS = "claude-opus-5-5"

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
