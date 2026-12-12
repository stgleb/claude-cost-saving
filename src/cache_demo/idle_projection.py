"""What an idle break costs a long cached session, with and without compacting first.

A projection, not a run: it takes the measured token usage of one completed cached run
from data/ and re-prices it under three variants of the same session.

- no-break: the session as measured, extended to the requested length.
- keep:     the cache expires after turn B (lunch), so turn B+1 reads nothing and writes its
            whole prompt again.
- compact:  right before the break, while the cache is still warm, one extra request reads
            the cached history and returns a summary. Turn B+1 then writes only the first
            prompt plus the summary, and every later turn reads a much shorter prefix.

Every cost comes from pricing.compute_cost. No API calls.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from cache_demo.idle_chart import write_idle_break_graph
from cache_demo.pricing import PRICING, Cost, TokenUsage, compute_cost
from cache_demo.report import READABLE_SCHEMAS, format_table

VARIANTS = ("no-break", "keep", "compact")
CACHED_TTLS = ("5m", "1h")
# The compaction request's new tokens: turn B's one-sentence reply (about 40 tokens) and the
# instruction asking for a summary.
COMPACTION_PROMPT_TOKENS = 150
PROG = "cache-demo-idle-projection"
EXIT_USAGE_ERROR = 2
# Opus 5.5, effort xhigh, 1h cache, 12,000-character chunks, 45 turns: about 4.4K tokens added
# per turn and 110K in the prompt by turn 25, close to a long Claude Code session.
DEFAULT_BASELINE = Path(
    "data/20261211T220056Z_claude-opus-5-5_xhigh_1h_chunk12000_iter45_afe79b.json"
)
HEADERS = ("variant", "requests", "prompt", "read", "write", "output", "before $", "break $",
           "after $", "total $", "vs no-break")
_USAGE_FIELDS = ("input_tokens", "cache_write_5m_tokens", "cache_write_1h_tokens",
                 "cache_read_tokens", "output_tokens")

EPILOG = f"""\
variants (one session, the cache expiring after turn B = --break-after):
  no-break  the baseline run as measured, extended to --turns; the cache never expires
  keep      the cache expires after turn B (lunch) and the history is kept: turn B+1 reads
            nothing and writes its whole prompt again
  compact   right before the break, one extra request reads the warm cache and returns a
            summary of --summary-tokens; turn B+1 writes the first prompt plus the summary,
            and every later turn reads that shorter prefix and grows as measured

The baseline must be a completed 5m or 1h run from data/ whose cache never missed (default:
{DEFAULT_BASELINE.name}). Turns past its end repeat its average growth and output. Writes are
priced at the baseline's TTL. --summary-tokens and --thinking-tokens are assumptions; only a
paid run can measure them.

columns: requests (compact adds the compaction request); prompt = read + write + uncached;
  before $ = turns 1..B; break $ = turn B+1, plus the compaction request in compact;
  after $ = the turns after that; vs no-break = total relative to no-break

chart: --out/idle_break_projection_<model>_<effort>_<ttl>_chunk<N>_turns<N>_break<B>.png, the
  cost of each request (keep's spike after the break) and the running cost of each variant

This is a projection from recorded token counts: no API calls, no key needed, free.
exit codes: 0 done, 2 bad arguments or unusable baseline
"""


class BaselineError(ValueError):
    """The file can't serve as a baseline; the message says why."""


@dataclass(frozen=True)
class Baseline:
    path: Path
    model: str
    effort: str
    cache_ttl: str
    chunk_size: int
    reply_limit: str
    turns: tuple[TokenUsage, ...]  # measured usage of each request, turn 1 first


@dataclass(frozen=True)
class Assumptions:
    turns: int = 50
    break_after: int = 25  # the cache expires after this turn
    summary_tokens: int = 2000  # length of the compaction summary
    thinking_tokens: int = 3000  # thinking tokens the compaction request spends


@dataclass(frozen=True)
class Request:
    kind: str  # "turn" or "compaction"
    turn: int  # the session turn; a compaction request carries the turn it follows
    usage: TokenUsage
    cost: Cost
    extrapolated: bool = False  # past the end of the baseline


@dataclass(frozen=True)
class Projection:
    variant: str
    break_after: int
    requests: tuple[Request, ...]

    @property
    def cost(self) -> Cost:
        return sum((r.cost for r in self.requests), Cost())

    def segments(self) -> tuple[Cost, Cost, Cost]:
        """Cost before the break (turns 1..B), at the break (any compaction request plus
        turn B+1) and after it."""
        before, at_break, after = Cost(), Cost(), Cost()
        for request in self.requests:
            if request.kind == "turn" and request.turn <= self.break_after:
                before += request.cost
            elif request.kind == "compaction" or request.turn == self.break_after + 1:
                at_break += request.cost
            else:
                after += request.cost
        return before, at_break, after


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=(
            "Project what an idle break (lunch) costs a long cached session: keep the history "
            "and let the cache expire, or compact it first. Re-prices a measured run from data/."
        ),
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    defaults = Assumptions()
    parser.add_argument("baseline", nargs="?", default=DEFAULT_BASELINE, type=Path,
                        help="completed 5m or 1h experiment file (default: the afe79b run)")
    parser.add_argument("--turns", type=_count(1), default=defaults.turns,
                        help=f"turns in the session (default: {defaults.turns})")
    parser.add_argument("--break-after", type=_count(0), default=defaults.break_after,
                        help=f"the cache expires after this turn (default: {defaults.break_after})")
    parser.add_argument("--summary-tokens", type=_count(0), default=defaults.summary_tokens,
                        help=f"assumed summary length (default: {defaults.summary_tokens:,})")
    parser.add_argument("--thinking-tokens", type=_count(0), default=defaults.thinking_tokens,
                        help="assumed thinking tokens of the compaction request "
                             f"(default: {defaults.thinking_tokens:,})")
    parser.add_argument("--out", default="images", type=Path,
                        help="folder for the chart, created if missing (default: images)")
    args = parser.parse_args(argv)
    assumptions = Assumptions(args.turns, args.break_after, args.summary_tokens,
                              args.thinking_tokens)

    try:
        baseline = load_baseline(args.baseline)
        projections = project(baseline, assumptions)
    except ValueError as error:  # BaselineError, or a break outside the session
        print(f"{PROG}: {error}", file=sys.stderr)
        return EXIT_USAGE_ERROR
    print(format_projection(baseline, assumptions, projections,
                            break_even_summary_tokens(baseline, assumptions)))
    print()
    print(write_idle_break_graph(projections, args.out / chart_name(baseline, assumptions),
                                 title=chart_title(baseline, assumptions),
                                 subtitle=chart_subtitle(baseline, assumptions)))
    return 0


def chart_name(baseline: Baseline, assumptions: Assumptions) -> str:
    return (f"idle_break_projection_{baseline.model}_{baseline.effort}_{baseline.cache_ttl}"
            f"_chunk{baseline.chunk_size}_turns{assumptions.turns}"
            f"_break{assumptions.break_after}.png")


def chart_title(baseline: Baseline, assumptions: Assumptions) -> str:
    return (f"A lunch break after turn {assumptions.break_after} of {assumptions.turns}: "
            f"{baseline.model}, effort {baseline.effort}, {baseline.cache_ttl} cache")


def chart_subtitle(baseline: Baseline, assumptions: Assumptions) -> str:
    return (f"Projected from the measured run {baseline.path.name}. keep: the cache expires "
            "and the whole history is written again. compact: the history is summarized "
            f"before lunch (assumed {assumptions.summary_tokens:,} summary + "
            f"{assumptions.thinking_tokens:,} thinking tokens).")


def format_projection(
    baseline: Baseline,
    assumptions: Assumptions,
    projections: dict[str, Projection],
    break_even: int | None,
) -> str:
    """Header with the settings and assumptions, one row per variant, then the conclusions."""
    measured = len(baseline.turns)
    extended = (f"; turns {measured + 1}-{assumptions.turns} extrapolated"
                if assumptions.turns > measured else "")
    header = [
        f"idle-break projection (no API calls): {baseline.model} | effort {baseline.effort}"
        f" | cache {baseline.cache_ttl} | reply {baseline.reply_limit}"
        f" | chunk {baseline.chunk_size:,} chars",
        f"  baseline {baseline.path} ({measured} measured turns{extended})",
        f"  {assumptions.turns} turns; the cache expires after turn {assumptions.break_after}"
        " (lunch)",
        f"  assumed for compact: summary {assumptions.summary_tokens:,} tokens, compaction "
        f"thinking {assumptions.thinking_tokens:,} tokens",
    ]
    break_even_line = (f"compacting pays while the summary stays under {break_even:,} tokens"
                       if break_even is not None else
                       "compacting never pays here, even with an empty summary")
    return "\n".join([*header, "", format_variants(projections), break_even_line])


def format_variants(projections: Mapping[str, Projection]) -> str:
    """One row per variant, then what the lunch costs and what compacting first saves."""
    reference = projections["no-break"].cost.total
    table = format_table(
        [HEADERS, *(_row(p, reference) for p in projections.values())], left_aligned=1
    )
    no_break, keep, compact = (projections[v].cost.total for v in VARIANTS)
    lunch, saved = keep - no_break, keep - compact
    conclusions = [
        f"lunch without compacting costs ${abs(lunch):.4f} {'more' if lunch >= 0 else 'less'}"
        f" than no break ({lunch / no_break:+.0%})",
        (f"compacting before lunch saves ${saved:.4f} ({saved / keep:.0%}) against keeping the "
         "history" if saved >= 0 else
         f"compacting before lunch costs ${-saved:.4f} ({-saved / keep:.0%}) more than keeping "
         "the history"),
    ]
    return "\n".join([*table, "", *conclusions])


def projection_from_document(doc: Mapping[str, Any]) -> Projection:
    """A saved cache-demo-idle-break run as a Projection: its recorded usage and cost per
    request, nothing extrapolated."""
    idle = doc["environment"]["idle_break"]
    cost_fields = [f.name for f in fields(Cost)]
    requests = tuple(
        Request(
            kind=entry.get("kind", "turn"),
            turn=int(entry["iteration"]),
            usage=TokenUsage(**{name: int(entry["usage"][name]) for name in _USAGE_FIELDS}),
            cost=Cost(**{name: float(entry["cost_usd"][name]) for name in cost_fields}),
        )
        for entry in doc["iterations"]
    )
    return Projection(idle["variant"], int(idle["break_after"]), requests)


def _row(projection: Projection, reference: float) -> tuple[str, ...]:
    usage = sum((r.usage for r in projection.requests), TokenUsage())
    before, at_break, after = projection.segments()
    total = projection.cost.total
    return (
        projection.variant,
        str(len(projection.requests)),
        f"{usage.prompt_tokens:,}",
        f"{usage.cache_read_tokens:,}",
        f"{usage.cache_write_tokens:,}",
        f"{usage.output_tokens:,}",
        f"{before.total:.4f}",
        f"{at_break.total:.4f}",
        f"{after.total:.4f}",
        f"{total:.4f}",
        f"{total / reference:.2f}x" if reference else "-",
    )


def _count(minimum: int):
    def parse(raw: str) -> int:
        try:
            value = int(raw)
        except ValueError:
            value = minimum - 1
        if value < minimum:
            raise argparse.ArgumentTypeError(f"must be a whole number >= {minimum}: {raw!r}")
        return value

    return parse


def load_baseline(path: Path) -> Baseline:
    """A completed 5m or 1h run whose cache chain never breaks."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        if doc.get("schema_version") not in READABLE_SCHEMAS:
            raise ValueError(f"schema_version {doc.get('schema_version')!r}")
        env = doc["environment"]
        usages = tuple(
            TokenUsage(**{name: int(entry["usage"][name]) for name in _USAGE_FIELDS})
            for entry in doc["iterations"]
        )
        baseline = Baseline(
            path=Path(path),
            model=env["model"],
            effort=env["effort"],
            cache_ttl=env["cache_ttl"],
            chunk_size=int(env["chunk_size"]),
            reply_limit=env.get("reply_limit", "bounded"),
            turns=usages,
        )
        status = doc["status"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise BaselineError(f"{path} is not a readable experiment file ({error!r})") from None

    if status != "completed":
        raise BaselineError(f"{path.name}: the run is {status!r}, not completed")
    if baseline.cache_ttl not in CACHED_TTLS:
        raise BaselineError(
            f"{path.name}: cache_ttl {baseline.cache_ttl!r}; the baseline must be a 5m or 1h run"
        )
    if baseline.model not in PRICING:
        raise BaselineError(f"{path.name}: no price row for {baseline.model!r}")
    if len(usages) < 2:
        raise BaselineError(f"{path.name}: the baseline needs at least 2 turns")
    for number in range(2, len(usages) + 1):
        previous, usage = usages[number - 2], usages[number - 1]
        expected = previous.cache_read_tokens + previous.cache_write_tokens
        if usage.cache_read_tokens != expected:
            raise BaselineError(
                f"{path.name}: cache miss at turn {number} (read {usage.cache_read_tokens:,} "
                f"of {expected:,}); the baseline must hit the cache on every turn"
            )
    return baseline


def project(baseline: Baseline, assumptions: Assumptions) -> dict[str, Projection]:
    """Variant name -> its projection, in VARIANTS order."""
    if not 1 <= assumptions.break_after < assumptions.turns:
        raise ValueError(
            f"the break must come after one of turns 1 to {assumptions.turns - 1}, "
            f"not after turn {assumptions.break_after}"
        )
    session = _extend(baseline, assumptions.turns)
    return {
        "no-break": _no_break(baseline, session, assumptions),
        "keep": _keep(baseline, session, assumptions),
        "compact": _compact(baseline, session, assumptions),
    }


def break_even_summary_tokens(baseline: Baseline, assumptions: Assumptions) -> int | None:
    """The longest summary for which compacting costs no more than keeping the history, or
    None when compacting costs more even with an empty summary."""

    def pays(summary: int) -> bool:
        options = Assumptions(assumptions.turns, assumptions.break_after, summary,
                              assumptions.thinking_tokens)
        variants = project(baseline, options)
        return variants["compact"].cost.total <= variants["keep"].cost.total

    if not pays(0):
        return None
    low, high = 0, 1
    while pays(high):  # every summary token costs more, so this ends
        low, high = high, high * 2
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (middle, high) if pays(middle) else (low, middle)
    return low


def _extend(baseline: Baseline, turns: int) -> list[tuple[TokenUsage, bool]]:
    """The baseline's turns up to `turns`; later turns repeat its average growth and output,
    each reading what the turn before it read and wrote."""
    measured = baseline.turns
    session = [(usage, False) for usage in measured[:turns]]
    growth = round(sum(u.cache_write_tokens for u in measured[1:]) / (len(measured) - 1))
    output = round(sum(u.output_tokens for u in measured) / len(measured))
    while len(session) < turns:
        previous = session[-1][0]
        usage = _usage(
            baseline.cache_ttl,
            uncached=measured[-1].input_tokens,
            read=previous.cache_read_tokens + previous.cache_write_tokens,
            written=growth,
            output=output,
        )
        session.append((usage, True))
    return session


def _no_break(
    baseline: Baseline, session: Sequence[tuple[TokenUsage, bool]], assumptions: Assumptions
) -> Projection:
    requests = [_request(baseline, "turn", n, u, x) for n, (u, x) in enumerate(session, 1)]
    return Projection("no-break", assumptions.break_after, tuple(requests))


def _keep(
    baseline: Baseline, session: Sequence[tuple[TokenUsage, bool]], assumptions: Assumptions
) -> Projection:
    """The cache is gone after the break: turn B+1 writes everything it would have read."""
    requests = []
    for number, (usage, extrapolated) in enumerate(session, 1):
        if number == assumptions.break_after + 1:
            usage = _usage(
                baseline.cache_ttl,
                uncached=usage.input_tokens,
                read=0,
                written=usage.cache_read_tokens + usage.cache_write_tokens,
                output=usage.output_tokens,
            )
        requests.append(_request(baseline, "turn", number, usage, extrapolated))
    return Projection("keep", assumptions.break_after, tuple(requests))


def _compact(
    baseline: Baseline, session: Sequence[tuple[TokenUsage, bool]], assumptions: Assumptions
) -> Projection:
    """A summary request on the warm cache before the break; afterwards the conversation is
    the first prompt plus the summary, and grows as measured from there."""
    ttl, cut = baseline.cache_ttl, assumptions.break_after
    requests = [
        _request(baseline, "turn", n, u, x) for n, (u, x) in enumerate(session[:cut], 1)
    ]
    last = session[cut - 1][0]
    compaction = _usage(
        ttl,
        uncached=last.input_tokens,
        read=last.cache_read_tokens + last.cache_write_tokens,
        written=COMPACTION_PROMPT_TOKENS,
        output=assumptions.summary_tokens + assumptions.thinking_tokens,
    )
    requests.append(_request(baseline, "compaction", cut, compaction, session[cut - 1][1]))

    first = session[0][0]
    previous: TokenUsage | None = None
    for number, (usage, extrapolated) in enumerate(session[cut:], cut + 1):
        if previous is None:  # turn B+1: the expired cache is written again, much shorter
            usage = _usage(
                ttl,
                uncached=usage.input_tokens,
                read=0,
                written=first.cache_read_tokens + first.cache_write_tokens
                + assumptions.summary_tokens,
                output=usage.output_tokens,
            )
        else:
            usage = _usage(
                ttl,
                uncached=usage.input_tokens,
                read=previous.cache_read_tokens + previous.cache_write_tokens,
                written=usage.cache_write_tokens,
                output=usage.output_tokens,
            )
        requests.append(_request(baseline, "turn", number, usage, extrapolated))
        previous = usage
    return Projection("compact", cut, tuple(requests))


def _usage(ttl: str, *, uncached: int, read: int, written: int, output: int) -> TokenUsage:
    return TokenUsage(
        input_tokens=uncached,
        cache_write_5m_tokens=written if ttl == "5m" else 0,
        cache_write_1h_tokens=written if ttl == "1h" else 0,
        cache_read_tokens=read,
        output_tokens=output,
    )


def _request(
    baseline: Baseline, kind: str, turn: int, usage: TokenUsage, extrapolated: bool
) -> Request:
    return Request(kind, turn, usage, compute_cost(PRICING[baseline.model], usage), extrapolated)
