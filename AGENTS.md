# AGENTS.md

Instructions for coding agents working in this repository. `README.md` is the human-facing guide:
what the paid runs in `data/` measured, how Claude's prompt caching docs line up with them, and
how to run the tool. `architecture.md` explains why the code is built the way it is. When you
resume work, read the hand-off at the top of `CHANGELOG.md` first: it has the current state, what
waits on the project owner, and the known issues.

## What this is

`cache-demo` is a Python command-line tool. It sends `alice_in_wonderland.txt` to Claude one chunk
at a time in a single growing conversation under one prompt-caching mode (`none`, `5m`, `1h` or
`miss`), and records each request's token usage and cost in `data/*.json`. `cache-demo-report`
compares the recorded runs, and the `plotting-experiment-costs` skill's script draws them as
graphs in `images/`.
`cache-demo-idle-projection` re-prices one recorded run as a session with a lunch break, with and
without compacting first, without calling the API.

## Commands

Run everything from the repository root; the book and `data/` are found relative to the current
directory.

```bash
uv sync                                          # install (Python from .python-version, deps from uv.lock)
uv run pytest                                    # all tests: offline, a few seconds, no API key needed
uv run cache-demo --help                         # settings reference; no API call
uv run cache-demo-report [DATA_DIR]              # comparison table of data/*.json; no API call
uv run .claude/skills/plotting-experiment-costs/scripts/plot_costs.py [DATA_DIR] [--out DIR]
                                                 # graphs of data/*.json into images/; no API call
uv run cache-demo-idle-projection [FILE]         # lunch break: keep vs compact, table + PNG; no API call
go -C presentation tool present -notes -play=false
                                                 # the Go present deck on 127.0.0.1:3999; no API call
cp .env.example .env                             # the user then adds their own key
uv run --env-file .env cache-demo                # PAID: one run (default CACHE_TTL=5m)
CACHE_TTL=none uv run --env-file .env cache-demo # PAID: values set in the environment win over .env
scripts/run_all_modes.sh                         # PAID: none, 5m, 1h, miss in turn, then the report
uv run --env-file .env cache-demo-reply-limit    # PAID: two 1h runs, bounded then unbounded replies
uv run --env-file .env cache-demo-idle-break     # PAID: no-break, keep, compact; 50 turns each (~$10.50)
uv run cache-demo-idle-break --compare F F F     # table + chart from saved idle-break runs; no API call
uv run cache-demo-reply-limit --help             # what it fixes and ignores; no API call
```

Exit codes of `cache-demo` (and `cache-demo-reply-limit`): 0 completed, 1 stopped (refusal or reply without text) or failed (API
error), 2 configuration error (nothing was sent), 130 interrupted.

## Rules

- **Paid runs need the user's go-ahead.** Every `cache-demo`, `cache-demo-reply-limit` and
  `cache-demo-idle-break` run (other than `--help` and `--compare`) and every
  `scripts/run_all_modes.sh` call bills the user's API key: a few cents per run, roughly
  $0.30–0.60 per sweep with the defaults. Tests, the report and the graphs are free.
- **Never read, print or commit `.env`** or the API key. `.env` is gitignored; `.env.example` is the
  template and ships with an empty key.
- **Two system prompts only:** `cache_modes.SYSTEM_PROMPT_TEMPLATES`, picked by `REPLY_LIMIT`. The
  `bounded` text must stay byte-identical, so new runs stay comparable with the files in `data/`.
- **Keep the prompt prefix byte-stable.** In the cached modes each request must start with exactly
  the bytes the previous request sent (system prompt, earlier messages, block structure); any
  change turns every request into a cache miss and silently invalidates the comparison. Only `miss`
  changes anything, and only the session id on the first line of the system prompt.
- **One cache marker per request,** on the newest user block (`cache_modes.build_request`). History
  entries never carry markers.
- **Never replay thinking blocks.** Assistant turns are re-sent as text blocks only
  (`cache_modes.HISTORY_POLICY`), in every mode.
- **Request shape:** `thinking={"type": "adaptive"}` plus `output_config={"effort": ...}`; never send
  `temperature`, `top_p`, `top_k` or `budget_tokens`. Fixed parameters live in
  `runner.REQUEST_SETTINGS` and are copied into every experiment file.
- **Prices:** `src/cache_demo/pricing.py` copies the pricing page
  (https://platform.claude.com/docs/en/about-claude/pricing). When adding a model or refreshing
  prices, copy every rate from that page, include the model's minimum cacheable prompt length, and
  update `PRICING_AS_OF`. Only add models that accept adaptive thinking.
- **Experiment file format:** if you change what a file contains, bump `recorder.SCHEMA_VERSION`
  and update `report.py`, `READABLE_SCHEMAS` in
  `.claude/skills/plotting-experiment-costs/scripts/plot_costs.py` and the README's description of
  the file.
- **Experiment files are user data:** don't delete, rewrite or commit files in `data/` unless asked.
- **Work test-first,** keep `uv run pytest` green, and commit one logical change at a time.

## Settings

| Variable | Default | Allowed |
|---|---|---|
| `ANTHROPIC_API_KEY` | required | non-empty |
| `CLAUDE_MODEL` | `claude-opus-5-5` | a key of `pricing.PRICING` |
| `CLAUDE_EFFORT` | `low` | `low`, `medium`, `high`, `xhigh`, `max` |
| `CACHE_TTL` | `5m` | `none`, `5m`, `1h`, `miss` (case-insensitive) |
| `CHUNK_SIZE` | `1024` | integer >= 1 (characters) |
| `ITERATIONS` | `10` | integer >= 1 |
| `REPLY_LIMIT` | `bounded` | `bounded`, `unbounded` (case-insensitive) |

Blank values count as unset. `load_config` reports every problem in one `ConfigError`. With
`uv run --env-file .env`, a variable already set in the shell wins over `.env`, even when it is
empty. That includes `ANTHROPIC_API_KEY`: an exported key is the one billed.

## Code map

```
src/cache_demo/
  config.py       Config; load_config(environ, known_models) validates all settings at once
  chunks.py       iter_chunks(path, size): fixed-size character chunks with offsets
  pricing.py      PRICING (USD per million tokens), TokenUsage.from_api(), Cost, compute_cost()
                  (also the no-cache baseline and Claude Haiku 5.5's long-prompt tier)
  cache_modes.py  CacheMode (write TTL, cache_control marker, session-id rotation, explanation),
                  SYSTEM_PROMPT_TEMPLATES (bounded, unbounded), HISTORY_POLICY,
                  build_request()
  recorder.py     ExperimentRecorder: start() creates data/<id>.json, add_iteration() adds usage,
                  cost and running totals, finish() records the outcome; atomic rewrite each time
  runner.py       run_experiment(): the iteration loop, REQUEST_SETTINGS, stop/fail/interrupt
                  handling, per-iteration notes, cache-miss check (require_cache_hits stops)
  cli.py          cache-demo: settings -> client -> recorder -> runner; console output; exit codes
  reply_limit.py  cache-demo-reply-limit: the same run twice, bounded then unbounded, CACHE_TTL
                  forced to 1h, require_cache_hits=True, CHUNK_SIZE default 1470; side-by-side table
  report.py       cache-demo-report: groups runs and prints the comparison table (stdlib only)
  idle_break.py   cache-demo-idle-break: three sessions (no-break, keep, compact) with the
                  break simulated by a new session id after turn B; compact sends one summary
                  request on the warm cache first; repeating chunks; require cache hits
                  everywhere else; comparison + chart; --compare redraws from files
  idle_projection.py  cache-demo-idle-projection: re-prices a completed 5m/1h run (default the
                  Opus xhigh 1h chunk-12000 file) as no-break, keep (cache expires after turn B)
                  and compact (summary request on the warm cache before the break); table,
                  break-even summary size, chart via idle_chart.build_idle_break_figure
  idle_chart.py   the idle-break chart (cost per request, running cost) for idle_projection
                  and idle_break (matplotlib)
  __main__.py     python -m cache_demo
scripts/run_all_modes.sh   runs the four modes, then the report
.claude/skills/plotting-experiment-costs/
                           SKILL.md (how to run, chart style guide) and scripts/plot_costs.py:
                           standalone uv script, running cost per iteration, one PNG per effort
                           plus one with every run; color = model, shade = effort, line style =
                           cache mode; --color-by reply-limit draws bounded blue, unbounded red
images/                    PNGs from plot_costs.py (cumulative_cost_<effort>.png, _all.png)
                           and cache-demo-idle-break (idle_break_measured_*.png); projection
                           charts from cache-demo-idle-projection are not committed
presentation/              the talk deck, in two versions: build_deck.py writes
                           cache-invalidation-priced.pptx from README.md and data/,
                           check_deck.py checks it (uv scripts, python-pptx, no API call);
                           cache-invalidation-priced.slide is the 13-slide version for Go's
                           present tool (go.mod pins the tool; present runs in presentation/,
                           so it never serves .env; images links to ../images for the charts);
                           assets/ holds the two README pictures hosted elsewhere, the
                           Karlton picture and the context-window diagram from Claude's docs;
                           its README.md has the build, check and run steps
tests/            one test file per module; conftest.py has FakeClient (records each
                  messages.create call, replies with real anthropic.types.Message objects),
                  make_message() and a small `book` fixture
```

## Experiment files

`data/<UTC time>_<model>_<effort>_<ttl>_<reply limit>_chunk<N>_iter<N>[_<tag>]_<run id>.json`,
`schema_version` 3, valid JSON after every iteration. Version 2 added `environment.reply_limit` and
the reply limit in the name. Version 3 added each entry's `kind` (`turn` or `compaction`),
`summary.requests` (turns plus compaction requests; `iterations_completed` counts turns), and the
optional tag and `environment.idle_break` block that `cache-demo-idle-break` writes. The report and
the graphs read versions 1 to 3 and treat version 1 files (all of `data/` from 2026-12-11) as
`bounded`. Top-level keys: `experiment_id`, `description`, `status`
(`running|completed|stopped|failed|interrupted`), `status_reason`, `started_at`, `finished_at`,
`environment`, `pricing`, `summary`, `iterations`. Each entry in `iterations` has `kind`,
`iteration`, `session_id`, `chunk`, `request_id`, `latency_ms`, `stop_reason`, `stop_details`,
`reply`, `notes`, `usage_raw`, `usage`, `cost_usd`, `cache_hit_ratio` and `session_totals`.
