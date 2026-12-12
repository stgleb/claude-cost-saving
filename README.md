# cache-demo

What does prompt caching actually save on Claude, and what does a cache miss cost? This demo
sends *Alice's Adventures in Wonderland* to Claude one chunk at a time in a single growing
conversation, under one of four caching patterns, and records the token usage and dollar cost of
every request in a self-contained JSON file in `data/`. A report then compares the runs side by
side.

## The four cache modes

Choose one with `CACHE_TTL`. Every mode sends the same conversation; only the cache marker and the
first line of the system prompt differ. Multipliers are relative to the base input price ($4 per
million tokens on Claude Opus 5.5).

| `CACHE_TTL` | What the request carries | What the prompt costs |
|---|---|---|
| `none` | no `cache_control` | the whole conversation at the input price (1x), on every request |
| `5m` | `cache_control: {type: ephemeral}` on the newest message | earlier turns are read from cache (0.05x; 0.1x on Haiku 5.5); only the new tokens are written (1.25x) |
| `1h` | `cache_control: {type: ephemeral, ttl: "1h"}` on the newest message | the same reads; new tokens are written at the 1-hour price (2x) |
| `miss` | the same marker as `1h`, but the first line of the system prompt changes every iteration | nothing is ever read back: the whole prompt is written at 2x on every request. This simulates an expired cache, the worst case. |

The first line of the system prompt is a random 8-character session id. In `none`, `5m` and `1h`
it stays the same for the whole run, so two runs never share cache entries. In `miss` it changes
on every iteration. Caching matches prompts by prefix, so a different first token means every
request misses.

## Quickstart

You need [uv](https://docs.astral.sh/uv/) (it fetches Python 3.12 if you don't have it) and a
Claude API key from the [Claude Console](https://platform.claude.com/).

```bash
uv sync
cp .env.example .env               # then put your key after ANTHROPIC_API_KEY=
uv run --env-file .env cache-demo  # one run with the defaults (CACHE_TTL=5m)
```

Every run makes real API calls and costs money; see [Rough cost](#rough-cost). If your shell
already exports `ANTHROPIC_API_KEY`, that key is used and billed, not the one in `.env`.

```bash
CACHE_TTL=miss uv run --env-file .env cache-demo   # a variable set like this wins over .env
scripts/run_all_modes.sh                           # none, 5m, 1h and miss in turn, then the report
uv run --env-file .env cache-demo-reply-limit      # bounded vs unbounded replies, 1h cache, two runs
uv run cache-demo-report                           # compare every experiment in data/
uv run cache-demo-plot                             # draw them as graphs in images/
uv run cache-demo-idle-projection                  # free: a lunch break mid-session, compacted or not
uv run --env-file .env cache-demo-idle-break       # the same break measured: three 50-turn runs (~$10.50)
uv run cache-demo --help                           # every setting; makes no API call
```

## Settings

Settings are environment variables, or lines in `.env`. A variable already set in your shell takes
precedence over the same line in `.env`, even when it is empty. Invalid values are all reported at
once, before any API call, and the command exits with code 2.

| Variable | Default | Allowed |
|---|---|---|
| `ANTHROPIC_API_KEY` | required | your API key |
| `CLAUDE_MODEL` | `claude-opus-5-5` | a model with a price row in `src/cache_demo/pricing.py` |
| `CLAUDE_EFFORT` | `low` | `low`, `medium`, `high`, `xhigh`, `max` |
| `CACHE_TTL` | `5m` | `none`, `5m`, `1h`, `miss` (case-insensitive) |
| `CHUNK_SIZE` | `1024` | characters of the book added per iteration, at least 1 |
| `ITERATIONS` | `10` | requests in the conversation, at least 1 |
| `REPLY_LIMIT` | `bounded` | `bounded` (one sentence of at most 25 words) or `unbounded` (a summary with no length limit) |

Run `cache-demo` from the repository root: it reads `alice_in_wonderland.txt` and writes to
`data/` relative to the current directory.

## What a run does

Iteration *n* appends the book's *n*-th chunk as a new user message and sends the whole
conversation, with adaptive thinking and the chosen effort, asking for a summary: one sentence of
at most 25 words, or of any length with `REPLY_LIMIT=unbounded`. The limit applies to the reply's
text only; thinking is set by the effort. The
reply's text is appended to the conversation for the next iteration; thinking blocks are never
sent back, in any mode. In the cached modes the only cache marker is on the newest message, so each
request reads what the previous one cached and writes only the new tokens.

The run ends after `ITERATIONS` requests, or earlier if the book runs out. A refusal or a reply
without text stops the run (exit code 1), an API error fails it (exit code 1), and Ctrl-C
interrupts it (exit code 130). Whatever happens, the experiment file records it.

A prompt shorter than the model's minimum cacheable length (512 tokens on Claude Opus 5.5) is
never cached. With the default 1,024-character chunks, iteration 1 is below that minimum in every
mode, and the iteration carries a note saying so.

In `5m` and `1h` mode every request should read everything the previous request read or wrote.
One that reads less carries a note such as `cache miss at iteration 7: read 0 of the 2,980 tokens
cached by iteration 6`.

## How costs are computed

Each response reports its tokens in four billed categories: uncached input, cache writes
(5-minute or 1-hour), cache reads, and output (which includes thinking). The cost of a request is

```
uncached × input + write_5m × 5m_write + write_1h × 1h_write + read × cache_read + output × output
```

with prices per million tokens. For Claude Opus 5.5:

| input | 5-minute write | 1-hour write | cache read | output |
|---|---|---|---|---|
| $4 | $5 (1.25x) | $8 (2x) | $0.20 (0.05x) | $20 |

The **no-cache baseline** prices the same tokens as if nothing were cached, with every prompt token
at the input price; `saved = baseline - cost`. Prices were copied from the
[pricing page](https://platform.claude.com/docs/en/about-claude/pricing) on 2026-12-11 into
`src/cache_demo/pricing.py`, and every experiment file stores the price row it used, so old
results stay readable after prices change.

## Reading the results

Each iteration prints one line. For example (illustrative numbers):

```
 3/10 | prompt 983 | uncached 3 | write 319 | read 661 | out 64 | $0.0030 | session $0.0103 | saved 13%
```

`prompt` is everything the model read (`uncached + write + read`), `$` is this request's cost,
`session` is the running total, and `saved` is the running saving against the no-cache baseline
(negative when caching costs more).

Each run writes `data/<UTC time>_<model>_<effort>_<ttl>_<reply limit>_chunk<N>_iter<N>_<run id>.json`
and rewrites it after every iteration, so an interrupted run still leaves valid JSON. Runs of
`cache-demo-idle-break` add a tag such as `idle-keep-b25` before the run id. The file
(`schema_version` 3) holds:

- `description`, `status` (`running`, `completed`, `stopped`, `failed` or `interrupted`) and
  `status_reason`
- `environment`: model, effort, chunk size, cache mode and its explanation, reply limit, request
  settings, the source file's name, length and SHA-256, the system prompt template used, the history
  policy, and library versions; idle-break runs add an `idle_break` block (variant, break turn,
  the compaction instruction)
- `pricing`: the price row used, with its source and date
- `iterations`: for each request, its kind (`turn`, or `compaction` for the summary request of
  an idle-break run), the session id, chunk offsets and preview, request id, latency, stop reason,
  reply, normalized and raw usage, cost, cache hit ratio, notes, and running session totals
- `summary`: turns completed, requests sent, token and cost totals, the saving against the
  baseline, and the overall cache hit ratio

Files written before `REPLY_LIMIT` existed have `schema_version` 1, no reply limit in their name or
environment, and count as `bounded`. Version 2 has no `kind` or `requests`; every entry is a turn.
The report and the graphs read all three versions.

`uv run cache-demo-report` groups runs that share a model, effort, chunk size and iteration count,
and lists the modes in the order none, 5m, 1h, miss, bounded before unbounded. Each row shows the
reply limit, tokens, cache hit ratio, input, output and total cost, the saving against the run's
own baseline, and the cost relative to the group's `none` run with the same reply limit.
`cache-demo-report --help` explains every column.

`uv run cache-demo-plot` draws the same runs as graphs: each run is one line showing the total
it had spent after each iteration. It writes one PNG per effort level
(`images/cumulative_cost_<effort>.png`) and one with every run
(`images/cumulative_cost_all.png`). The legend labels each line `model_effort_cachemode`, for
example `claude-opus-5-5_high_1h`, with `_unbounded` appended for unbounded runs. Color shows the
model, shade the effort (darker is higher) and line style the cache mode (solid `none`, dash-dot
`5m`, dashed `1h`, dotted `miss`); unbounded runs are drawn with dots. The
cost axis is logarithmic, because the runs in `data/` span about 400x. Pass a different folder
as the first argument, or `--out DIR` to write the PNGs somewhere else. `--color-by reply-limit`
colors lines by reply limit instead (bounded blue, unbounded red), for a folder holding just a
`cache-demo-reply-limit` pair; other runs with the same reply limit would share a color.

![Running cost of every run in data/](images/cumulative_cost_all.png)

### What to expect

With the defaults, total cost should rank **5m < 1h < none < miss**, with `miss` paying roughly
twice what `none` pays for the prompt. That ranking needs enough iterations. A 1-hour write costs
2x the input price, so a token must be read back at least twice before 1-hour caching beats no
caching; 5-minute caching (1.25x) breaks even after one read. Tokens added near the end of a run
are read back only once or twice, so with very few iterations (3, say) `1h` costs more than
`none`.

`findings.md` has the measured results of 36 runs at 20 iterations. `1h` cost 0.28x–0.89x of
`none` and `miss` 1.27x–1.96x. Caching discounts only the prompt, so the more the model thinks, the
closer both ratios get to 1x.

`caching.md` checks Claude's prompt caching docs against these runs: what the cache holds, how a
session grows each turn, how effort and thinking change that, and what each model charges.

## Bounded vs unbounded replies

`uv run --env-file .env cache-demo-reply-limit` asks whether the reply limit in the system prompt
saves money. It makes two paid runs with the same settings: first `REPLY_LIMIT=bounded` (one
sentence of at most 25 words), then `unbounded` (a summary of any length). The limit applies to the
visible reply only; thinking still follows `CLAUDE_EFFORT`.

Both runs use the 1-hour cache, whatever `CACHE_TTL` says, and every request must hit it. The first
request must write the cache, and each later request must read everything the previous one read or
wrote. A miss stops the run, and if the bounded run doesn't complete, the unbounded run is skipped.
The first request needs at least the model's minimum cacheable length (512 tokens on the 5.5
models), so `CHUNK_SIZE` defaults to 1,470 characters here instead of 1,024.

Each run is saved to `data/` like any other, and the command ends with a side-by-side table: words
per reply, output tokens per request (thinking included), cache reads and writes, and input, output
and total cost, followed by the unbounded/bounded ratios. Exit codes are the same as `cache-demo`'s.

## A lunch break mid-session: compact first or not

`uv run cache-demo-idle-projection` asks what an idle break costs a long session, and whether
compacting the conversation before you leave pays off. It makes no API calls. It takes the
measured token usage of one completed `5m` or `1h` run from `data/` and prices the same session
three ways:

- **no-break**: the run as measured. The cache never expires.
- **keep**: the cache expires after turn B (lunch), and the history is kept as it is. Turn B+1
  can read nothing, so it writes its whole prompt to the cache again.
- **compact**: right before lunch, while the cache is still warm, one extra request reads the
  history from the cache and returns a summary. After lunch, turn B+1 writes only the system
  prompt, the summary and the new turn, and every later turn reads that shorter prefix.

The default baseline is the Opus 5.5 `xhigh` `1h` run with 12,000-character chunks. It adds about
4,400 tokens per turn and holds about 110,000 tokens at turn 25, which is close to a long Claude
Code session. With 50 turns and the break after turn 25, the projection gives:

| Variant | Total | vs no-break |
|---|---|---|
| no-break | $3.35 | 1.00x |
| keep | $4.21 | 1.26x |
| compact | $2.94 | 0.88x |

Compacting before lunch saves 30% against keeping the history, and it beats no lunch at all:
keep pays $0.93 for the turn after lunch, compact pays $0.18 for its summary and that turn, and
every later turn reads about 108,000 fewer tokens.

Options: `--turns`, `--break-after`, and the two assumptions, `--summary-tokens` (default 2,000)
and `--thinking-tokens` (default 3,000, spent by the compaction request). The command prints the
break-even summary size: compacting stays cheaper than keeping while the summary is shorter than
about 40,000 tokens. Turns past the end of the baseline repeat its average growth and output, and
the chart shades them. The chart goes to `images/` (`--out` to change that), and nothing is
written to `data/`. The repository keeps only the measured chart below, not the projected ones.

Context size decides the saving. On the 1,470-character run (about 15,000 tokens at turn 25)
compacting saves 6%. There the summary request and the turn after lunch cost $0.135, a little
more than keep's $0.129 miss, and the whole saving comes from the shorter prefix afterwards.

What the projection leaves out:

- In Claude Code the system prompt and tool definitions, often tens of thousands of tokens,
  survive compaction, and any expiry writes them again. Here the system prompt is under 100
  tokens, so only the history counts.
- A summary loses detail. This measures cost, not the quality of the work after lunch.
- Claude Code turns produce more output than these one-sentence replies. Compaction doesn't change
  output, so that lowers the percentage saved, not the dollars.
- The summary and thinking sizes are assumptions; only a paid run measures them.

### Measuring it: `cache-demo-idle-break`

`uv run --env-file .env cache-demo-idle-break` runs the three variants for real, one after the
other, with the same settings. The defaults are Opus 5.5 (`CLAUDE_MODEL`), the effort in
`CLAUDE_EFFORT`, a 1-hour cache, 12,000-character chunks, 50 turns and a break after turn 25
(`BREAK_AFTER`). The book starts again when the session outlasts it. Those are three paid runs:
expect about $10–11 at effort `xhigh`.

- The break is simulated, not waited for. From turn B+1 on, the session id on the first line of
  the system prompt changes, so nothing cached before the break can be read. The bill is the one
  an expired cache produces.
- In compact, one extra request goes out after turn B, with the session's system prompt and
  history and a user message asking for a summary of at most 1,500 words. It reads the warm cache.
  Its reply, after a one-line preamble, becomes the only message of the history from turn B+1 on.
  Thinking blocks are never replayed.
- Every other request must read everything cached before it. An unplanned miss stops the run and
  skips the rest, and so does a summary cut off by `max_tokens`.

Measured on 2026-12-12 with the defaults at effort `xhigh` ($10.62 for the three runs):

| Variant | Total | vs no-break |
|---|---|---|
| no-break | $3.34 | 1.00x |
| keep | $4.20 | 1.26x |
| compact | $3.08 | 0.92x |

Compacting before lunch saved 27% against keeping the history. The summary ran to 2,364 words
(5,164 tokens), longer than the 1,500 asked for and than the projection assumed. Fed that size,
the projection matches the measured totals to within 1.2% (`findings.md`).

![Measured: a lunch break after turn 25 of 50](images/idle_break_measured_claude-opus-5-5_xhigh_1h_chunk12000_turns50_break25.png)

Each run is saved to `data/` with `idle-<variant>-b<B>` in its name. The command ends with the
comparison table, the measured summary request (cached tokens read, output and thinking tokens,
summary words) and a chart in `images/idle_break_measured_*.png`. To redraw both from saved runs
for free, run `uv run cache-demo-idle-break --compare FILE FILE FILE`.

## Rough cost

With the defaults (Claude Opus 5.5, effort `low`, 1,024-character chunks, 10 iterations), expect
about $0.04–0.07 for `1h`, $0.10–0.13 for `none` and $0.19–0.21 for `miss`; `5m` should cost about
a cent less than `1h`. A full sweep with `scripts/run_all_modes.sh` comes to roughly $0.35–0.50.
These figures come from the first 10 iterations of the Opus 5.5 runs at effort `medium` in
`findings.md`. The prompt side ($0.094 for `none`, $0.039 for `1h`, $0.186 for `miss`) doesn't
depend on effort; the number of thinking tokens does, and it varies from run to run. Without
caching, cost grows roughly with the square of `ITERATIONS`, because every request re-sends the
whole conversation: at 20 iterations an Opus 5.5 run cost $0.41–0.49 with `none` below effort
`max`, and $1.24 at `max`.

## Development

```bash
uv run pytest
```

The tests run offline: a fake client returns real SDK response objects. `AGENTS.md` has the code
map and the project rules, `architecture.md` explains the design choices, and `caching.md`
reads Claude's caching docs against the measured runs. `CHANGELOG.md` records what changed and
why.
