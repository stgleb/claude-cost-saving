# Architecture

`cache-demo` measures what Claude's prompt caching costs under four patterns. A **run** is one
experiment: a single conversation that grows by one passage of *Alice's Adventures in Wonderland*
per **iteration**. Each iteration sends the whole conversation as one request and records that
request's token usage and cost. This document covers how the code is laid out and why. `AGENTS.md`
has the commands and rules, `README.md` explains the results, and `CHANGELOG.md` holds the history
and the current hand-off.

## Data flow

```
shell environment + .env (loaded by `uv run --env-file`)
  |
  v
config.load_config ---------------> Config (validated settings)
  |
  v
cli.main
  |-- make_client(api_key) -------> anthropic.Anthropic
  |-- ExperimentRecorder.start ---> data/<experiment>.json   (status "running")
  |
  v
runner.run_experiment, once per iteration:
  chunks.iter_chunks          next passage of the book
  cache_modes.session_ids     session id for this request
  cache_modes.build_request   system prompt + history + new passage (+ cache marker)
  client.messages.create      one API request
  TokenUsage.from_api         usage split into billed categories
  compute_cost                cost, plus the no-cache baseline
  recorder.add_iteration      append the record, update totals, rewrite the file
  cli.format_iteration        one console line
  |
  v
recorder.finish(status)       completed | stopped | failed | interrupted

report.main:  data/*.json  ->  one comparison table per group of settings
```

## Modules

| Module | Job | Side effects |
|---|---|---|
| `config.py` | reads and validates the seven settings; reports every problem in one `ConfigError` | none |
| `chunks.py` | splits the book into fixed-size character chunks with offsets | reads the book |
| `pricing.py` | price table, usage normalization, cost and no-cache baseline | none |
| `cache_modes.py` | the four modes, the system prompt, history entries, request building | random session ids |
| `recorder.py` | the experiment document, running totals, atomic saves | reads the book for its fingerprint; writes `data/` |
| `runner.py` | the iteration loop and the failure policy | calls the client it receives |
| `cli.py` | wires the real dependencies, prints progress, maps outcomes to exit codes | reads the environment; prints |
| `reply_limit.py` | runs the bounded and unbounded variants under a 1h cache and compares them | reads the environment; prints |
| `report.py` | the comparison table over saved experiments, standard library only | reads `data/` |
| `idle_break.py` | runs no-break, keep and compact sessions with a simulated idle break, then compares them | reads the environment; calls the client; writes `data/` and a PNG; prints |
| `idle_projection.py` | re-prices one saved cached run as a session with an idle break: no-break, keep, compact | reads one file; writes a PNG to `images/` |
| `idle_chart.py` | the idle-break chart that `idle_projection` and `idle_break` save | writes a PNG |

The running-cost graphs (one per effort and one with every run) are drawn by
`.claude/skills/plotting-experiment-costs/scripts/plot_costs.py`, a standalone uv script outside the
package: it reads `data/` and writes `images/`. It copies the few constants it needs, and
`tests/test_plot_costs.py` checks the copies against the package.

The modules that decide what to send and what it costs (`config`, `chunks`, `pricing`,
`cache_modes`) hold no client and make no network calls. The runner receives the client, the clock
and the session-id generator as parameters, and `cli.main` receives the client factory, so tests
drive the whole loop offline.

## Design choices

### A growing conversation as the workload

Caching pays off when consecutive requests share a long prefix. A conversation that grows by
appending turns is the common case in chat and agent applications. Without caching its cost grows
with the square of the iteration count, because every request re-sends everything before it, and
that is the cost caching removes. A fixed document queried by independent questions would test a
static prefix only.

### One cache marker, on the newest user block

The cached modes put a single `cache_control` marker on the last content block of the newest user
message. History entries never carry one. The marker is not part of the cache key, so moving it
forward each turn keeps request *n* a byte-for-byte prefix of request *n+1*. The API finds the
previous request's cache entry by looking back from the breakpoint (up to 20 blocks), and each
iteration adds two or three blocks. A single marker stays inside the four-breakpoint limit and
keeps write and read counts easy to attribute. The system prompt gets no marker of its own: at
under 100 tokens it falls short of the 512-token minimum.

### The session id on the first line of the system prompt

A request renders tools, then system, then messages, and the cache matches by prefix. The first
line of the system prompt holds a random 8-hex-character session id, which does two jobs:

- In `none`, `5m` and `1h` the id stays fixed for the run. Two runs started back to back get
  different ids, so neither reads the other's cache and every run starts cold.
- In `miss` the runner draws a new id for every request. A different first token changes every
  prefix, so no request can read what the previous one wrote. This meets the requirement to change
  the very first token of the session on each iteration.

### `miss` writes with the 1-hour TTL

The project owner chose this so that every miss pays the 2x write price. `miss` sends the same
marker as `1h`, so each request writes its whole prompt at twice the input price and never reads
it back. It models an application whose cache expires between uses, the worst case. With 5-minute
writes a miss would cost 1.25x.

### Replies go back as text only

Every mode re-sends earlier replies as their text blocks and drops the thinking blocks. The four
modes then send requests of the same shape, which keeps the comparison fair. The API allows leaving
thinking blocks out of history, and replaying them after the system prompt changes can return a 400
on Claude Opus 5.5, which would break `miss`. The runner also drops blank text blocks, which the
API rejects.

### Request settings

Each request sends `thinking: {type: "adaptive"}`, `output_config: {effort}` and
`max_tokens: 16000`. The fixed parts live in `runner.REQUEST_SETTINGS`, which the recorder copies
into every experiment file. Newer models reject `budget_tokens`, and the SDK's default API version
(2026-10-21) doesn't accept sampling parameters, so the code sends neither.

Requests are non-streaming. The reply is one sentence, and 16,000 tokens leaves room for thinking
at any effort while staying within what the SDK allows without streaming. The task (summarize each
passage in one sentence of at most 25 words) keeps output small and steady, so the input side,
where caching acts, dominates the cost.

`REPLY_LIMIT=unbounded` swaps in a second system prompt without the length limit
(`cache_modes.SYSTEM_PROMPT_TEMPLATES`). It exists to measure what the limit itself is worth: the
limit shortens the visible reply, but at high effort most output tokens are thinking, which the
prompt doesn't bound. Longer replies also grow the history, so they show up again as cache writes
and reads. The `bounded` text is the original prompt, byte for byte, so its runs compare directly
with the version-1 files in `data/`. The default effort, `low`, keeps thinking tokens and their
run-to-run noise down.

### Chunks measured in characters

`CHUNK_SIZE` counts characters. Character offsets need no tokenizer, come out the same on every
run, and appear in every iteration record (`start_char`, `end_char`). The reader opens the book
with `newline=""`, so line endings reach the API untouched. Token counts come from the API's usage
report. The trade-off is uneven chunk sizes in tokens: a 1,024-character chunk of this book comes
to roughly 250 to 300 tokens.

### Hard-coded prices, copied into every file

No API publishes prices, so `pricing.py` copies them from the pricing page and records the date in
`PRICING_AS_OF`. Every experiment file stores the row it used, which keeps old results readable
after prices change. Each row also holds the model's minimum cacheable prompt length, which the
runner uses to explain an iteration with no cache activity. Claude Haiku 5.5's row carries its
higher rates for prompts above 100,000 tokens. The table lists only models that accept adaptive
thinking, and `load_config` rejects any other model before the first request, because the code
could not price it.

### One place for cost math

`TokenUsage.from_api` splits the SDK's usage into five billed categories: uncached input, 5-minute
writes, 1-hour writes, cache reads and output (thinking included). When a response lacks the
per-TTL breakdown, it charges every write at the TTL the mode asked for. `compute_cost` holds the
only cost formula in the code. It also prices a no-cache baseline, the same tokens with every
prompt token at the input rate, so `saved = baseline - cost` goes negative for `miss` and for `1h`
on short runs.

### Self-contained experiment files, rewritten atomically

The requirements call for files that describe their own environment. Each file holds a
one-sentence description, the status and its reason, the environment (settings, cache-mode
explanation, request settings, the book's name, length and SHA-256, the prompt template, the
history policy, library versions), the price row, a summary, and one record per iteration. Each
record also keeps the raw usage (`usage_raw`), including fields the normalizer ignores, such as the
thinking token count.

The recorder writes `<name>.json.tmp` and renames it over `<name>.json` when the run starts, after
every iteration, and at the finish. A crash or Ctrl-C therefore leaves valid JSON with every
finished iteration. File names start with a UTC timestamp, encode the settings and end with a
random run id, so they sort by time and two runs never collide. Readers check `schema_version` to
detect a format change. Version 2 added the reply limit. Version 3 added each entry's kind (`turn`
or `compaction`), the count of requests next to the count of turns, and the optional block and
name tag of the idle-break driver. The readers accept versions 1 to 3 and treat version-1 runs as
`bounded`, which is what they were.

### Failure policy

| Event | File status | Exit code | Reason |
|---|---|---|---|
| invalid settings | no file | 2 | stop before spending anything |
| book not found | no file | 2 | paths are relative to the working directory |
| refusal, or a reply without text | `stopped` | 1 | the owner's choice: record it and stop |
| API error (after the SDK retries rate limits and server errors twice) | `failed` | 1 | the run can't continue |
| Ctrl-C | `interrupted` | 130 | shell convention for SIGINT |
| any other exception | `failed`, then re-raised | traceback | a crashed run must not look like it is still running |
| the book ends before `ITERATIONS` | `completed`, with a reason | 0 | the data covers all the text there is |

### Settings from the environment

Settings come from environment variables only, as the requirements specify. `uv run --env-file
.env` loads `.env`, so the project needs no dotenv package. uv never replaces a variable the shell
already sets, even an empty one. One-off overrides such as `CACHE_TTL=miss uv run --env-file .env
cache-demo` work because of that rule, and it also lets an exported `ANTHROPIC_API_KEY` win over
the key in `.env`; the README and the missing-key error both say so. `load_config` collects every
problem before it reports, so you fix them all in one pass.

### Built for offline tests

`run_experiment` takes the client, the clock and the session-id factory as parameters, and
`cli.main` takes a client factory. The test `FakeClient` returns real `anthropic.types.Message`
objects, so the parsing code meets the SDK's actual types, and it records every request, so tests
can compare prefixes and history between iterations. The sweep script runs against a stub `uv` on
a restricted `PATH`. No test reaches the network or needs a key.

### The report

`cache-demo-report` uses the standard library only. It groups runs by model, effort, chunk size and
requested iterations, and lists each group in the order none, 5m, 1h, miss, bounded before
unbounded. The "vs none" column divides by the latest completed `none` run in the group with the
same reply limit, and only for runs that completed as many iterations: a partial run costs less for the wrong reason. The report skips unrelated JSON files in
`data/` with a warning.

### The graphs

`plot_costs.py` (the `plotting-experiment-costs` skill) draws each run's running cost (`session_totals.cost_usd.total` after every
iteration) as one line, one PNG per effort level plus one with every run. It reads the files
the same way the report does and skips unrelated JSON with a warning. It also skips files with
no iterations.

- **Log cost axis.** In `data/`, the cheapest first request (Claude Haiku 5.5) cost $0.00007
  and the most expensive run (Opus `max` `none`) $1.24. On a linear axis every Haiku line
  would lie on zero.
- **One look per run.** Color follows the model family, shade the effort and line style the
  cache mode, so a run looks the same in its effort graph and in the all-runs graph. The legend
  spells out `model_effort_cachemode`, so a line never depends on color alone. Each family's
  shades are an OKLCH ramp at one hue, checked with a color-vision-deficiency validator: every
  ramp steps visibly, and the three families stay apart at every effort. Families without a
  ramp are drawn in gray.
- **Bounded vs unbounded in two colors.** In a `cache-demo-reply-limit` pair both runs share
  model, effort and cache mode, so the default look gives them the same color and only the dots
  tell them apart. `--color-by reply-limit` draws bounded blue and unbounded red, two slots of
  the dataviz reference palette that pass its color-vision-deficiency and contrast checks. The
  dots stay, so the difference never rests on color alone. It is opt-in, because over all of
  `data/` it would give every run with the same reply limit the same color.
- **matplotlib.** Drawing PNGs needs a plotting library, so `matplotlib` is a dependency. The
  graphs use its object API (`Figure` and `savefig`, no `pyplot`), so no display backend is
  needed. `report.py` doesn't import it and stays standard-library only.

### The sweep script

`scripts/run_all_modes.sh` runs the four modes with the same settings, then the report. A run that
exits 1 doesn't end the sweep, so the report can still show it. Exit 2 (bad settings) or 130
(Ctrl-C) stops it at once, since later runs would fail the same way or the user wants out. The
script sticks to constructs that work in macOS's bash 3.2.

### The reply-limit driver

`cache-demo-reply-limit` runs the conversation twice through the same `run_experiment`, changing
only `REPLY_LIMIT`, so the two runs differ in the system prompt alone. It is a Python command
rather than a script like `run_all_modes.sh` because it has to switch on `require_cache_hits` and
read both saved files back for the comparison.

- **1-hour cache, forced.** `CACHE_TTL` is overwritten before `load_config`, so a value in `.env`
  can't turn the comparison into something else. The two variants have different system prompts,
  so each run builds and reads its own cache; they never share one.
- **Every request must hit.** The runner's cache-miss check compares each request's cache reads
  with the previous request's reads plus writes, which matched every `1h` run in `data/`. In
  `cache-demo` a miss is a note; here it stops the run, because a run with a miss no longer
  measures the reply limit alone. The first request can't read anything, so it must write instead.
- **A larger default chunk.** At 1,024 characters the first request is about 480 tokens, under
  the 512-token minimum, so it caches nothing and the second request has nothing to read. The
  chunk-1470 runs in `data/` started at about 650 tokens and cached from the first request.
- **Bounded first, and only then unbounded.** If the bounded run stops or fails, the unbounded
  run would have nothing to compare with, so it is skipped and the exit code says why.

### The idle-break projection

`cache-demo-idle-projection` asks what a lunch break costs a long session, and whether compacting
before it pays. It is a projection from recorded token counts, not a run. A real expiry needs an
idle hour, and the token arithmetic follows from the documented cache rules, which every `1h`
run in `data/` matched.

- **Built on a measured run.** The baseline must be a completed `5m` or `1h` run whose cache chain
  never broke (each turn reads exactly what the turn before it read and wrote), so the per-turn
  growth and output are real. Turns past its end repeat its average growth and output and are
  flagged, and the chart shades them.
- **keep.** After an expiry the API bills the next request as if nothing were cached: turn B+1
  writes everything it would have read. Every later turn is unchanged, since it reads what B+1
  wrote.
- **compact.** The summary request goes out before the break, while the cache is warm, so it reads
  the whole history at the cache-read price and writes only its own small instruction
  (`COMPACTION_PROMPT_TOKENS`). Its output is the summary plus thinking, the two assumptions. Turn
  B+1 writes the first prompt plus the summary. After that the conversation grows by the
  measured amounts, but every turn reads a much shorter prefix. That shorter prefix accounts for
  most of the saving, not the break itself.
- **One cost formula.** Every request goes through `pricing.compute_cost`, with writes at the
  baseline's TTL. `break_even_summary_tokens` searches for the longest summary that still costs
  no more than keep, which shows how much the conclusion depends on the assumed summary size.
- **The chart lives in `idle_chart.py`.** `build_idle_break_figure` takes the projections duck-typed and
  imports `idle_projection` only for type checking, so the two modules don't import each other.
  The three variants are blue (no-break), red (keep) and green (compact), as the project owner
  asked; the validator passes them all-pairs, with red and green in the color-vision-deficiency
  floor band. So every line is also named at its end, and the no-break reference is dashed and
  drawn on top, where it stays visible while keep costs the same per request.
- **What it leaves out.** The system prompt here is under 100 tokens. In Claude Code the system
  prompt and tool definitions survive compaction and are written again after any expiry, which
  shrinks the relative saving. Output, which compaction doesn't touch, is larger there too. A
  paid version would draw a new session id at the break, the way `miss` does, to bill an expiry
  without waiting for one.

### The idle-break driver

`cache-demo-idle-break` measures what the projection computes. It runs its own loop rather than
`run_experiment`, because the compact variant sends a request that isn't a turn and swaps the
history in the middle of the session. It reuses `build_request`, the history helpers, the
recorder and the runner's stop policy.

- **A simulated expiry.** Waiting an hour per run would cost time, not accuracy. After turn B the
  driver draws a new session id, the same way `miss` does for every request, so turn B+1 can read
  nothing cached before the break. An unexpired cache would not change the bill, so the run
  measures exactly what an expiry costs.
- **Compaction on the warm cache.** The summary request is the session's request B+1 with a user
  message asking for a summary in place of the next passage. It reads everything turn B cached
  and writes only its own few tokens. Its reply, after a fixed preamble, becomes the history:
  one user message, followed by the next passage as a second user message, which the API merges
  into one turn. The cache marker stays on the newest user block, so later turns stay
  byte-stable.
- **Planned and unplanned misses.** The turn after the break must read nothing and write its
  prompt. Every other request, the summary request included, must read everything the request
  before it read or wrote. Anything else stops the run and skips the rest, so a paid run never
  goes on measuring the wrong thing. A summary cut off by `max_tokens` stops it too.
- **Schema 3.** The summary request is saved as an entry of kind `compaction` with the turn it
  follows, so the files tell turns and requests apart and the graphs place it halfway between
  turns. The `idle_break` block records the variant, the break turn and the exact texts sent.
- **The book repeats.** Fifty 12,000-character chunks need the book about four times;
  `iter_chunks(..., repeat=True)` starts it again, so every turn adds the same amount.
- **Comparison and chart.** `projection_from_document` turns a saved run into the same
  `Projection` the projection command uses, so the measured table and chart come from the same
  code as the projected ones.

## What the numbers should show

A cached token costs 1.25x (5-minute write) or 2x (1-hour write) once, then 0.05x per read (0.1x on
Claude Haiku 5.5). Sent twice without caching it costs 2x, so a 5-minute write breaks even after
one read and a 1-hour write needs two. With the default ten iterations the expected ranking is
5m < 1h < none < miss, with `miss` paying about twice what `none` pays for prompts. With three
iterations `1h` costs more than `none`. A token model produced these figures. Thirty-six paid runs
at 20 iterations confirmed 1h < none < miss and the 2x prompt cost of `miss` (`cache-demo-report`);
nobody has measured `5m` or a three-iteration run yet.

## Limitations

- One workload: an append-only text conversation. No tools, images, batches or streaming.
- With the default chunk size, iteration 1 (478–482 tokens in the measured runs) falls short of
  the 512-token minimum and never caches.
- Back-to-back requests can't show the 1-hour TTL's advantage, which is surviving gaps of more than
  5 minutes between requests.
- The final review left five code gaps open (details in `CHANGELOG.md`): `CHUNK_SIZE` of 48 or
  less can produce whitespace-only passages; SIGTERM and SIGHUP leave the file at `running`; effort
  isn't checked against the model; no test sends a request through the real SDK; nothing flags an
  unexpected cache miss.

## Extending

- **A new model:** add a row to `PRICING` with every rate from the pricing page and the model's
  minimum cacheable length, update `PRICING_AS_OF`, and confirm the model accepts adaptive thinking.
- **A new cache mode:** extend `CacheMode` (`write_ttl`, `cache_control`, `rotates_session_id`, the
  explanation), `VALID_CACHE_TTLS` in `config.py`, `MODE_ORDER` in `report.py`, the loop in
  `run_all_modes.sh`, and the docs.
- **A change to the experiment file:** bump `recorder.SCHEMA_VERSION`, update the reader in
  `report.py`, and update the file description in `README.md` and `AGENTS.md`.
- **Cache-miss reasons:** the SDK's `messages.create` accepts a `diagnostics` option that might
  report why a request missed the cache. Nobody has checked whether the API offers it to this
  account yet.
