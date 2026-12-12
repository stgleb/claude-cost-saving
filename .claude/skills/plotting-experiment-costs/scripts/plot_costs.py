# /// script
# requires-python = ">=3.10"
# dependencies = ["matplotlib>=3.10.9"]
# ///
"""Graphs of every cache-demo experiment file. From the repository root:

    uv run .claude/skills/plotting-experiment-costs/scripts/plot_costs.py [DATA_DIR] [--out DIR]


Each run becomes one line: the total USD it had spent after each iteration. One PNG per
effort level, plus one with every run. A line's legend label is model_effort_cachemode,
with _unbounded appended for runs whose replies had no length limit. Color follows the
model, shade the effort (darker is higher) and line style the cache mode; unbounded runs
get dot markers. A run looks the same in every graph it appears in.

With --color-by reply-limit, color shows the reply limit instead: bounded blue, unbounded red.
That is for graphs of runs that differ only in their reply limit, such as the pair
cache-demo-reply-limit records.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, NullFormatter

# Standalone: no cache_demo imports. These copy cache_demo.config and cache_demo.report; when
# recorder.SCHEMA_VERSION goes up, add the new version to READABLE_SCHEMAS.
VALID_EFFORTS = ("low", "medium", "high", "xhigh", "max")
VALID_REPLY_LIMITS = ("bounded", "unbounded")
MODE_ORDER = ("none", "5m", "1h", "miss")
READABLE_SCHEMAS = (1, 2, 3)  # schema 1 predates REPLY_LIMIT: every run was bounded

FILE_PREFIX = "cumulative_cost"

# One shade per effort in VALID_EFFORTS order (low ... max), light to dark. Each family keeps
# one OKLCH hue; lightness steps from 0.765 to 0.485. Checked with a color-vision-deficiency
# validator: every ramp steps visibly, and the three families stay apart at every effort.
EFFORT_SHADES = {
    "opus": ("#7ab6ff", "#4d9ffd", "#3689e5", "#1b73cd", "#015eb2"),  # blue
    "sonnet": ("#fe9261", "#ec773f", "#d36127", "#bb4b01", "#9c3d00"),  # orange
    "haiku": ("#06ce94", "#06b783", "#06a072", "#068a62", "#057452"),  # aqua
}
OTHER_SHADES = ("#a8a8a8", "#8f8f8f", "#767676", "#5e5e5e", "#474747")  # any other family
MODE_LINESTYLES = {"none": "-", "5m": "-.", "1h": "--", "miss": ":"}
# --color-by reply-limit: slots 1 (blue) and 8 (red) of the dataviz reference palette. On white
# they pass the validator's checks: color-vision-deficiency separation (worst, protan, ΔE 23),
# normal-vision separation (ΔE 34) and 3:1 contrast.
REPLY_LIMIT_COLORS = {"bounded": "#257de0", "unbounded": "#ec4647"}
COLOR_BY = ("model", "reply-limit")
TEXT, MUTED, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
LARGE_FIGURE_FROM = 13  # runs; bigger figures leave room for a long legend

EPILOG = """\
graphs (one line per run, legend label model_effort_cachemode[_unbounded]):
  cumulative_cost_<effort>.png   the runs at one effort level
  cumulative_cost_all.png        every run
  y: total USD spent after each iteration, on a log scale
  color = model, shade = effort (darker is higher), line style = cache mode
  (solid none, dash-dot 5m, dashed 1h, dotted miss); dots mark unbounded replies

--color-by reply-limit: color = reply limit instead (blue bounded, red unbounded); line
  styles and dots stay. Meant for runs that differ only in their reply limit, such as a
  cache-demo-reply-limit pair: other runs with the same reply limit share a color.
"""


@dataclass(frozen=True)
class Series:
    model: str
    effort: str
    cache_ttl: str
    reply_limit: str
    status: str
    started_at: str
    experiment_id: str
    # Turn of each request; a compaction request sits halfway after the turn it follows.
    iterations: tuple[float, ...]
    cumulative_usd: tuple[float, ...]  # session total after each request
    idle_variant: str | None = None  # cache-demo-idle-break: no-break, keep or compact

    @property
    def settings(self) -> str:
        text = f"{self.model}_{self.effort}_{self.cache_ttl}"
        # Bounded runs keep the label they had before reply limits existed.
        if self.reply_limit != "bounded":
            text += f"_{self.reply_limit}"
        return f"{text}_{self.idle_variant}" if self.idle_variant else text

    @property
    def run_id(self) -> str:
        return self.experiment_id.rsplit("_", 1)[-1]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="plot_costs.py",
        description="Draw the running cost of every cache-demo experiment in a folder.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("data_dir", nargs="?", default="data", type=Path,
                        help="folder with experiment files (default: data)")
    parser.add_argument("--out", default="images", type=Path,
                        help="folder for the PNG files, created if missing (default: images)")
    parser.add_argument("--color-by", choices=COLOR_BY, default="model",
                        help="what line color shows (default: model)")
    args = parser.parse_args(argv)

    runs, skipped = load_series(args.data_dir)
    for warning in skipped:
        print(f"plot_costs.py: {warning}", file=sys.stderr)
    if not runs:
        print(f"plot_costs.py: no experiment files in {args.data_dir}/; run cache-demo first.",
              file=sys.stderr)
        return 1
    for path in write_graphs(runs, args.out, color_by=args.color_by):
        print(path)
    return 0


def load_series(data_dir: Path) -> tuple[list[Series], list[str]]:
    """Every experiment file with at least one iteration, plus a warning for each other file."""
    runs: list[Series] = []
    skipped: list[str] = []
    for path in sorted(data_dir.glob("*.json")):
        try:
            run = _read_series(path)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            skipped.append(f"skipped {path.name}: not a readable experiment file ({error!r})")
            continue
        if not run.iterations:
            skipped.append(f"skipped {path.name}: no iterations to plot")
            continue
        runs.append(run)
    return runs, skipped


def _read_series(path: Path) -> Series:
    doc = json.loads(path.read_text(encoding="utf-8"))
    version = doc.get("schema_version")
    if version not in READABLE_SCHEMAS:
        raise ValueError(f"schema_version {version!r}")
    env = doc["environment"]
    iterations = doc["iterations"]
    return Series(
        model=env["model"],
        effort=env["effort"],
        cache_ttl=env["cache_ttl"],
        reply_limit=env["reply_limit"] if version >= 2 else "bounded",
        status=doc["status"],
        started_at=doc["started_at"],
        experiment_id=doc["experiment_id"],
        iterations=tuple(
            int(entry["iteration"]) + (0.5 if entry.get("kind") == "compaction" else 0)
            for entry in iterations
        ),
        cumulative_usd=tuple(float(entry["session_totals"]["cost_usd"]["total"])
                             for entry in iterations),
        idle_variant=(env.get("idle_break") or {}).get("variant"),
    )


def labels(runs: Sequence[Series]) -> list[str]:
    """Legend labels: model_effort_cachemode, plus the run id when two runs share settings
    and the status when a run did not complete."""
    counts = Counter(run.settings for run in runs)
    result = []
    for run in runs:
        text = run.settings
        if counts[text] > 1:
            text += f"_{run.run_id}"
        if run.status != "completed":
            text += f" ({run.status})"
        result.append(text)
    return result


def style(run: Series, color_by: str = "model") -> tuple[str, str]:
    """(color, line style): color from the model family and effort, or from the reply limit
    with color_by="reply-limit"; line style from the cache mode."""
    linestyle = MODE_LINESTYLES.get(run.cache_ttl, "-")
    if color_by == "reply-limit":
        return REPLY_LIMIT_COLORS[run.reply_limit], linestyle
    shades = EFFORT_SHADES.get(_family(run.model), OTHER_SHADES)
    shade = min(_rank(run.effort, VALID_EFFORTS), len(shades) - 1)
    return shades[shade], linestyle


def build_figures(runs: Sequence[Series], *, color_by: str = "model") -> dict[str, Figure]:
    """File stem -> figure: one per effort present, in effort order, then every run."""
    efforts = sorted({run.effort for run in runs}, key=lambda e: (_rank(e, VALID_EFFORTS), e))
    figures = {
        f"{FILE_PREFIX}_{effort}": build_figure(
            [run for run in runs if run.effort == effort],
            f"Running cost per iteration, effort {effort}",
            color_by=color_by,
        )
        for effort in efforts
    }
    figures[f"{FILE_PREFIX}_all"] = build_figure(runs, "Running cost per iteration, all efforts",
                                                 color_by=color_by)
    return figures


def build_figure(runs: Sequence[Series], title: str, *, color_by: str = "model") -> Figure:
    runs = sorted(runs, key=_legend_order)
    size = (13, 9) if len(runs) >= LARGE_FIGURE_FROM else (10, 6)
    figure = Figure(figsize=size, dpi=150, layout="constrained")
    axes = figure.add_subplot()
    for run, name in zip(runs, labels(runs)):
        color, linestyle = style(run, color_by)
        marker = None if run.reply_limit == "bounded" else "o"
        axes.plot(run.iterations, run.cumulative_usd, label=name, color=color,
                  linestyle=linestyle, linewidth=1.5, marker=marker, markersize=3)

    axes.set_yscale("log")
    axes.yaxis.set_major_formatter(FuncFormatter(_dollars))
    axes.yaxis.set_minor_formatter(NullFormatter())
    last = int(max(max(run.iterations) for run in runs))
    axes.set_xlim(1, max(last, 2))
    axes.set_xticks(_iteration_ticks(last))
    axes.set_title(title, loc="left", color=TEXT)
    axes.set_xlabel("Iteration", color=MUTED)
    axes.set_ylabel("Cumulative cost (USD, log scale)", color=MUTED)
    _recessive(axes)
    axes.legend(loc="upper left", bbox_to_anchor=(1.01, 1), frameon=False, fontsize=8,
                labelcolor=TEXT, handlelength=3)
    return figure


def write_graphs(runs: Sequence[Series], out_dir: Path, *, color_by: str = "model") -> list[Path]:
    """Save every figure from build_figures() as out_dir/<stem>.png; return the paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for stem, figure in build_figures(runs, color_by=color_by).items():
        path = out_dir / f"{stem}.png"
        figure.savefig(path)
        paths.append(path)
    return paths


def _recessive(axes) -> None:
    """Light grid, no top or right spine, muted ticks: the data stays in front."""
    axes.grid(True, which="major", color=GRID, linewidth=0.6)
    axes.set_axisbelow(True)
    for side in ("top", "right"):
        axes.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        axes.spines[side].set_color(AXIS)
    axes.tick_params(colors=MUTED, which="both")


def _family(model: str) -> str:
    return model.removeprefix("claude-").split("-")[0]


def _rank(value: str, order: Sequence[str]) -> int:
    return order.index(value) if value in order else len(order)


def _legend_order(run: Series) -> tuple[int, str, int, int, int, str]:
    return (
        _rank(_family(run.model), list(EFFORT_SHADES)),
        run.model,
        _rank(run.effort, VALID_EFFORTS),
        _rank(run.cache_ttl, MODE_ORDER),
        _rank(run.reply_limit, VALID_REPLY_LIMITS),
        run.started_at,
    )



def _iteration_ticks(last: int) -> list[int]:
    """1, the last iteration, and the multiples of a round step: at most about six ticks."""
    step = next((s for s in (1, 2, 5, 10, 20, 50, 100, 200, 500) if last / s <= 5), last)
    return sorted({1, last, *range(step, last + 1, step)})


def _dollars(value: float, _position: float) -> str:
    return "$" + f"{value:.10f}".rstrip("0").rstrip(".")


if __name__ == "__main__":
    sys.exit(main())
