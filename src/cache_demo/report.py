"""Comparison table of every experiment file: `uv run cache-demo-report [DATA_DIR]`.

Runs with the same model, effort, chunk size and iteration count form a group;
within a group the cache modes are listed none, 5m, 1h, miss, bounded replies before
unbounded ones. The runs of cache-demo-idle-break form a group of their own per break
point, with the variant after the mode (1h:keep). No third-party dependencies.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from cache_demo.config import VALID_REPLY_LIMITS

MODE_ORDER = ("none", "5m", "1h", "miss")
READABLE_SCHEMAS = (1, 2, 3)  # schema 1 predates REPLY_LIMIT: every run was bounded
IDLE_BREAK_ORDER = ("no-break", "keep", "compact")
HEADERS = ("mode", "reply", "status", "iters", "prompt", "read", "write", "hit",
           "input $", "output $", "total $", "saved", "vs none")
LEFT_ALIGNED = 3  # mode, reply and status; every other column is a number

COLUMNS_HELP = """\
columns (totals over the iterations each run completed):
  reply     REPLY_LIMIT: bounded (one sentence of at most 25 words) or unbounded
  iters     iterations completed
  prompt    prompt tokens = cache reads + cache writes + uncached input
  read      tokens read from cache        write  tokens written to cache
  hit       share of prompt tokens read from cache
  input $   cost of the prompt tokens     output $  cost of the output tokens
  saved     total cost below the same tokens billed without caching
  vs none   total cost relative to the latest completed "none" run in the group with
            the same reply limit (shown only for runs that completed as many iterations)
"""


@dataclass(frozen=True)
class Run:
    name: str
    model: str
    effort: str
    chunk_size: int
    iterations: int  # requested
    cache_ttl: str
    reply_limit: str
    status: str
    started_at: str
    completed: int
    prompt_tokens: int
    read_tokens: int
    write_tokens: int
    hit_ratio: float
    input_usd: float
    output_usd: float
    total_usd: float
    baseline_usd: float
    idle_variant: str | None = None  # cache-demo-idle-break: no-break, keep or compact
    break_after: int | None = None

    @property
    def group(self) -> tuple[str, str, int, int, int]:
        return (self.model, self.effort, self.chunk_size, self.iterations,
                self.break_after or 0)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cache-demo-report",
        description="Compare the cost of every cache-demo experiment in a folder.",
        epilog=COLUMNS_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("data_dir", nargs="?", default="data", type=Path,
                        help="folder with experiment files (default: data)")
    args = parser.parse_args(argv)

    runs, skipped = load_runs(args.data_dir)
    for warning in skipped:
        print(f"cache-demo-report: {warning}", file=sys.stderr)
    if not runs:
        print(f"cache-demo-report: no experiment files in {args.data_dir}/; run cache-demo first.",
              file=sys.stderr)
        return 1
    print(format_report(runs))
    return 0


def load_runs(data_dir: Path) -> tuple[list[Run], list[str]]:
    """Every experiment file in `data_dir`, plus a warning for each JSON file that isn't one."""
    runs: list[Run] = []
    skipped: list[str] = []
    for path in sorted(data_dir.glob("*.json")):
        try:
            runs.append(_read_run(path))
        except (OSError, ValueError, KeyError, TypeError) as error:
            skipped.append(f"skipped {path.name}: not a readable experiment file ({error!r})")
    return runs, skipped


def _read_run(path: Path) -> Run:
    doc = json.loads(path.read_text(encoding="utf-8"))
    version = doc.get("schema_version")
    if version not in READABLE_SCHEMAS:
        raise ValueError(f"schema_version {version!r}")
    env = doc["environment"]
    summary = doc["summary"]
    tokens = summary["tokens"]
    cost = summary["cost_usd"]
    idle = env.get("idle_break") or {}
    return Run(
        name=path.name,
        model=env["model"],
        effort=env["effort"],
        chunk_size=env["chunk_size"],
        iterations=env["iterations_requested"],
        cache_ttl=env["cache_ttl"],
        reply_limit=env["reply_limit"] if version >= 2 else "bounded",
        status=doc["status"],
        started_at=doc["started_at"],
        completed=summary["iterations_completed"],
        prompt_tokens=tokens["prompt_tokens"],
        read_tokens=tokens["cache_read_tokens"],
        write_tokens=tokens["cache_write_tokens"],
        hit_ratio=summary["cache_hit_ratio"],
        input_usd=cost["input_side"],
        output_usd=cost["output"],
        total_usd=cost["total"],
        baseline_usd=cost["no_cache_baseline"],
        idle_variant=idle.get("variant"),
        break_after=idle.get("break_after"),
    )


def format_report(runs: Sequence[Run]) -> str:
    groups: dict[tuple[str, str, int, int, int], list[Run]] = defaultdict(list)
    for run in runs:
        groups[run.group].append(run)

    sections = []
    for (model, effort, chunk_size, iterations, break_after), members in sorted(groups.items()):
        members.sort(key=_display_order)
        title = f"{model} | effort {effort} | chunk {chunk_size:,} chars | {iterations} iterations"
        if break_after:
            title += f" | lunch break after turn {break_after}"
        table = format_table(
            [HEADERS, *(_row(run, _reference(members, run.reply_limit)) for run in members)]
        )
        sections.append("\n".join([title, *table]))
    return "\n\n".join([*sections, COLUMNS_HELP.rstrip()])


def _display_order(run: Run) -> tuple[int, int, int, str]:
    return (
        _rank(run.cache_ttl, MODE_ORDER),
        _rank(run.reply_limit, VALID_REPLY_LIMITS),
        _rank(run.idle_variant or "", IDLE_BREAK_ORDER),
        run.started_at,
    )


def _rank(value: str, order: Sequence[str]) -> int:
    return order.index(value) if value in order else len(order)


def _reference(runs: Sequence[Run], reply_limit: str) -> Run | None:
    """The latest completed run without caching and with the same reply limit: what the
    other modes are compared to."""
    candidates = [
        r for r in runs
        if r.cache_ttl == "none" and r.reply_limit == reply_limit and r.status == "completed"
    ]
    return max(candidates, key=lambda r: r.started_at, default=None)


def _row(run: Run, reference: Run | None) -> tuple[str, ...]:
    saved = (
        round(100 * (run.baseline_usd - run.total_usd) / run.baseline_usd)
        if run.baseline_usd
        else 0
    )
    versus = "-"
    if reference is not None and reference.total_usd and run.completed == reference.completed:
        versus = f"{run.total_usd / reference.total_usd:.2f}x"
    return (
        f"{run.cache_ttl}:{run.idle_variant}" if run.idle_variant else run.cache_ttl,
        run.reply_limit,
        run.status,
        str(run.completed),
        f"{run.prompt_tokens:,}",
        f"{run.read_tokens:,}",
        f"{run.write_tokens:,}",
        f"{run.hit_ratio:.0%}",
        f"{run.input_usd:.4f}",
        f"{run.output_usd:.4f}",
        f"{run.total_usd:.4f}",
        f"{saved}%",
        versus,
    )


def format_table(
    rows: Sequence[Sequence[str]], left_aligned: int = LEFT_ALIGNED
) -> list[str]:
    """Rows of cells as aligned lines: the first `left_aligned` columns padded on the right,
    the rest (numbers) on the left."""
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return [
        "  ".join(
            cell.ljust(width) if i < left_aligned else cell.rjust(width)
            for i, (cell, width) in enumerate(zip(row, widths))
        ).rstrip()
        for row in rows
    ]
