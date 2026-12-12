---
name: plotting-experiment-costs
description: Use when redrawing the cost graphs in images/ after new runs land in data/, plotting cache-demo experiment JSON files (running cost per iteration, per effort or all runs, colored by model or by reply limit), or writing a new matplotlib chart for this repository that should look like the existing ones.
---

# Plotting experiment costs

`scripts/plot_costs.py` draws every experiment file in `data/` as one line of running cost
(USD after each iteration) and writes the PNGs in `images/`. It is a standalone uv script:
matplotlib only, no `cache_demo` imports. It makes no API call, so it is free to run.

## Run it

From the repository root (the default folders are relative to the current directory):

```bash
uv run .claude/skills/plotting-experiment-costs/scripts/plot_costs.py              # data/ -> images/
uv run .claude/skills/plotting-experiment-costs/scripts/plot_costs.py DATA --out DIR
uv run .claude/skills/plotting-experiment-costs/scripts/plot_costs.py --color-by reply-limit
uv run .claude/skills/plotting-experiment-costs/scripts/plot_costs.py --help
```

| Output | Content |
|---|---|
| `cumulative_cost_<effort>.png` | the runs at one effort, one file per effort present |
| `cumulative_cost_all.png` | every run |

It prints each written path. Exit codes: 0 means it drew the graphs, 1 means no readable experiment files, 2 means bad arguments. It
skips unreadable files or files with no iterations and warns about each one on stderr.

- Rerun it after new paid runs. Commit the PNGs only when the user asks.
- `--color-by reply-limit` is for runs that differ only in their reply limit, such as a
  `cache-demo-reply-limit` pair. Any other run with the same reply limit gets the same color.
- The idle-break chart is not drawn by this script. `cache-demo-idle-projection` and
  `cache-demo-idle-break --compare` draw it through `src/cache_demo/idle_chart.py`.

## What it reads

Schema versions 1 to 3 (`READABLE_SCHEMAS`). Fields used: `schema_version`, `experiment_id`,
`status`, `started_at`; `environment.model`, `.effort`, `.cache_ttl`, `.reply_limit` (schema
≥ 2; otherwise `bounded`), `.idle_break.variant`; per entry in `iterations`: `iteration`,
`kind` (a `compaction` sits at iteration + 0.5), `session_totals.cost_usd.total`.

When `recorder.SCHEMA_VERSION` goes up, add the version to `READABLE_SCHEMAS` in the script.
`tests/test_plot_costs.py::test_the_standalone_copies_match_the_package` fails until you do.

## Style guide

Use these rules for any new chart in this repository. The script and `idle_chart.py` follow them.

| Element | Rule |
|---|---|
| Figure | `matplotlib.figure.Figure(figsize=..., dpi=150, layout="constrained")`, never `pyplot` global state; 10×6 in, 13×9 from 13 lines up (long legend) |
| Axes | `_recessive(axes)`: grid `#e7e7e7` 0.6 pt behind the data, no top/right spine, left/bottom spine `#c2c2c2`, ticks `#666666` |
| Text | title `loc="left"` in `#191919`; axis labels in `#666666` |
| Cost axis | log scale when runs span orders of magnitude; `$` formatter with trailing zeros stripped (`_dollars`), minor labels off |
| Iteration axis | from 1 to the last iteration; ticks from `_iteration_ticks(last)`: 1, the last, and multiples of a round step (≤ ~6) |
| Legend | outside right (`loc="upper left", bbox_to_anchor=(1.01, 1)`), no frame, fontsize 8, `handlelength=3` so line styles read |
| Color | model family; shade = effort, light (`low`) to dark (`max`), from `EFFORT_SHADES`: opus blue, sonnet orange, haiku aqua, other families gray |
| Line style | cache mode: `-` none, `-.` 5m, `--` 1h, `:` miss |
| Markers | dots (`markersize=3`) only on unbounded-reply runs |
| Reply-limit colors | bounded `#257de0`, unbounded `#ec4647` |
| Other y quantities | linear axis with fixed limits for bounded values (ratios: 0–1 with `PercentFormatter(xmax=1)`) |
| Few lines | name each line at its end instead of (or as well as) a legend; `idle_chart._end_labels` in the package shows how |
| Consistency | a run has the same color and style in every figure it appears in; sort runs with `_legend_order` (family, model, effort, mode, reply limit, start time) |

## A new chart over experiment files

Load the plotting script by path and reuse its loading and styling rather than copying the palette. Then a run looks the same in every chart. `tests/test_plot_costs.py` loads it the same way:

```python
import importlib.util, sys
from pathlib import Path

SCRIPT = Path(".claude/skills/plotting-experiment-costs/scripts/plot_costs.py")
spec = importlib.util.spec_from_file_location("plot_costs", SCRIPT)
pc = importlib.util.module_from_spec(spec)
sys.modules["plot_costs"] = pc  # dataclasses look the module up by name
spec.loader.exec_module(pc)

runs, skipped = pc.load_series(Path("data"))  # Series per file, warnings for the rest
runs = sorted(runs, key=pc._legend_order)
# per run: color, linestyle = pc.style(run, color_by); label from pc.labels(runs);
# axes: pc._recessive(axes), pc._iteration_ticks(last); text colors pc.TEXT / pc.MUTED
```

Read any other per-entry field (such as `cache_hit_ratio` or `usage`) from the JSON yourself
and match it to its run by `experiment_id`. Write the PNG to `images/` only when the user wants
it kept, and commit it only when asked.

## Adding a model family

Add a five-shade ramp to `EFFORT_SHADES`: one hue, with lightness stepping from light to dark. Check it against the other
ramps with the `dataviz` skill's color validator. It must stay distinguishable under color-vision deficiency at every effort. A family
without a ramp draws in gray (`OTHER_SHADES`). Fable runs are in `data/` but have no ramp
yet, so they are gray now. Add a test in `tests/test_plot_costs.py` like
`test_each_model_has_its_own_color`.

## Common mistakes

- **Running it from outside the repository root.** It finds no `data/` and exits 1. Pass `DATA`
  and `--out` explicitly.
- **Importing `cache_demo` into the script.** It has to run in its own uv environment. Copy the constant
  instead, and extend the drift test.
- **Styling a run differently in one figure.** Always derive color and line style from the run
  itself (`style(run, color_by)`), never from its position in the list.
- **Using `plt.figure()`/`plt.savefig()`.** It leaks state between figures and in tests. Build a
  `Figure` and call `figure.savefig(path)`.
