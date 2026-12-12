"""The idle-break chart: cost per request and running cost of the no-break, keep and compact
variants of one session. cache-demo-idle-projection and cache-demo-idle-break draw it.
"""

from __future__ import annotations

import textwrap
from collections.abc import Mapping, Sequence
from itertools import accumulate
from pathlib import Path
from typing import TYPE_CHECKING

from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter

if TYPE_CHECKING:  # idle_projection imports this module to draw its chart
    from cache_demo.idle_projection import Projection

# The idle-break charts: blue, red and green, as the project owner asked; slots 1, 8 and 6
# of the same palette. They pass its all-pairs checks on white (normal vision ΔE 29.2, 3:1
# contrast), but red and green sit in the color-vision-deficiency floor band (protan ΔE 8.3,
# tritan 7.4), which is legal only with secondary encoding: every line is named at its end,
# and the no-break reference is dashed.
IDLE_BREAK_COLORS = {"no-break": "#257de0", "keep": "#ec4647", "compact": "#008a17"}
IDLE_BREAK_LINESTYLES = {"no-break": "--", "keep": "-", "compact": "-"}
# no-break on top: after the break keep costs the same per request, and the dashes over
# orange show that the two coincide instead of hiding the reference.
IDLE_BREAK_ZORDER = {"no-break": 3, "keep": 2, "compact": 2}
SUBTITLE_WIDTH = 140  # characters per line at fontsize 9 across the 10-inch figure
EXTRAPOLATED_FILL = "#f3f3f3"

TEXT, MUTED, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"


def build_idle_break_figure(
    projections: Mapping[str, Projection], *, title: str, subtitle: str
) -> Figure:
    """Two panels over the session's turns: the cost of each request (a compaction request
    sits halfway between the turns it separates), then the running cost, each line named
    with its total at its end. A dotted line marks the break; turns past the measured run
    are shaded."""
    figure = Figure(figsize=(10, 7.5), dpi=150, layout="constrained")
    top, bottom = figure.subplots(2, 1, sharex=True, height_ratios=(1, 1.3))
    ends = []
    for variant, projection in projections.items():
        xs = [r.turn + 0.5 if r.kind == "compaction" else r.turn for r in projection.requests]
        costs = [r.cost.total for r in projection.requests]
        running = list(accumulate(costs))
        look = {"color": IDLE_BREAK_COLORS[variant],
                "linestyle": IDLE_BREAK_LINESTYLES[variant], "linewidth": 2,
                "zorder": IDLE_BREAK_ZORDER[variant]}
        top.plot(xs, costs, label=variant, **look)
        bottom.plot(xs, running, label=variant, **look)
        ends.append((running[-1], xs[-1], f"{variant} ${running[-1]:.2f}"))

    any_projection = next(iter(projections.values()))
    last = max(r.turn for r in any_projection.requests)
    lunch = any_projection.break_after + 0.5
    extrapolated = [r.turn for r in any_projection.requests if r.extrapolated]
    for axes in (top, bottom):
        axes.axvline(lunch, color=MUTED, linestyle=":", linewidth=1)
        if extrapolated:
            axes.axvspan(min(extrapolated) - 0.5, last, color=EXTRAPOLATED_FILL, zorder=0,
                         linewidth=0)
        axes.set_ylim(bottom=0)
        axes.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"${value:.2f}"))
        _recessive(axes)
    top.annotate("lunch: cache expires", xy=(lunch, 1), xycoords=("data", "axes fraction"),
                 xytext=(-4, -2), textcoords="offset points", ha="right", va="top",
                 color=MUTED, fontsize=9)
    if extrapolated:  # top right of the upper panel stays clear of every line
        top.annotate("extrapolated", xy=(last, 1), xycoords=("data", "axes fraction"),
                     xytext=(-4, -2), textcoords="offset points", ha="right", va="top",
                     color=MUTED, fontsize=9)
    _end_labels(bottom, ends)

    top.set_title("Cost of each request", loc="left", color=TEXT)
    bottom.set_title("Running cost of the session", loc="left", color=TEXT)
    bottom.set_xlim(1, last)
    bottom.set_xticks(_iteration_ticks(last))
    bottom.set_xlabel("Turn", color=MUTED)
    top.legend(loc="upper left", frameon=False, fontsize=9, labelcolor=TEXT, handlelength=3)
    figure.suptitle(title, x=0.01, ha="left", color=TEXT)
    figure.supxlabel(textwrap.fill(subtitle, SUBTITLE_WIDTH), x=0.01, ha="left", color=MUTED,
                     fontsize=9)
    return figure


def write_idle_break_graph(
    projections: Mapping[str, Projection], path: Path, *, title: str, subtitle: str
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    build_idle_break_figure(projections, title=title, subtitle=subtitle).savefig(path)
    return path


def _recessive(axes) -> None:
    """Light grid, no top or right spine, muted ticks: the data stays in front."""
    axes.grid(True, which="major", color=GRID, linewidth=0.6)
    axes.set_axisbelow(True)
    for side in ("top", "right"):
        axes.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        axes.spines[side].set_color(AXIS)
    axes.tick_params(colors=MUTED, which="both")


def _end_labels(axes, ends: Sequence[tuple[float, float, str]]) -> None:
    """Name each line just right of its last point, nudged apart so no two labels touch."""
    top = max(y for y, _, _ in ends)
    gap = 0.07 * top
    placed: list[float] = []
    for y, x, text in sorted(ends):
        y = max([y, *(p + gap for p in placed[-1:])])
        placed.append(y)
        axes.text(x + 0.6, y, text, va="center", ha="left", color=TEXT, fontsize=9,
                  clip_on=False)



def _iteration_ticks(last: int) -> list[int]:
    """1, the last iteration, and the multiples of a round step: at most about six ticks."""
    step = next((s for s in (1, 2, 5, 10, 20, 50, 100, 200, 500) if last / s <= 5), last)
    return sorted({1, last, *range(step, last + 1, step)})
