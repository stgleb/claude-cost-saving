# Changelog

This file records what changed and why. It opens with a hand-off for whoever picks up the work
next, human or agent. `AGENTS.md` lists the commands and rules, and `architecture.md` explains the
design.

## Hand-off (2026-12-14)

Update this section whenever the state below changes.

### Resuming

1. Read `CLAUDE.md`, which imports `AGENTS.md`.
2. Run `uv sync` and `uv run pytest`; expect 248 passed, offline, in about 5 seconds.
3. Check `git log --oneline` and `git status` against the state below.
4. Read "Waiting on the project owner" before doing anything that costs money or leaves this
   machine.

### State

- Version 0.1.0 on `main`, pushed to `origin` (GitHub) on 2026-12-11. `main` tracks
  `origin/main`.
- Every planned piece exists: the `cache-demo` command, `cache-demo-report`, the plotting script,
  `cache-demo-reply-limit`, `cache-demo-idle-projection`, `cache-demo-idle-break`,
  `scripts/run_all_modes.sh`, `README.md`, `AGENTS.md`, `CLAUDE.md`, `architecture.md` and this
  file.
- `README.md` (rewritten 2026-12-12 on branch `prompt-caching-analysis`) is the one narrative:
  what the 51 runs measured, Claude's prompt caching docs checked against them, and a short guide
  to running the tool. It replaces `findings.md` and `caching.md`; `git show 739ece4:findings.md`
  and `git show 739ece4:caching.md` keep their full tables. Its replayed-thinking figures are a
  projection from recorded token counts; no run has sent thinking back.
- On 2026-12-12 `idle-break-projection` (the idle-break work and schema 3) was merged into
  `main` and pushed, together with `reply-limit-driver` under it. `prompt-caching-analysis` (the
  README rewrite) followed the same day.
- The idle-break question is answered (README, "A lunch break"): in a 50-turn Opus `xhigh` 1h
  session that loses its cache after turn 25, keep cost $4.20, compact $3.08 and no break $3.34.
  The projection, fed the measured summary size, matched within 1.2%.
- `images/` holds the graphs `plot_costs.py` (the `plotting-experiment-costs` skill) draws from `data/` and the measured idle-break
  chart. The projection charts were removed at the owner's request; `cache-demo-idle-projection`
  still draws one when run, so don't commit it. Rerun `plot_costs.py` after new paid runs, and
  commit the regenerated PNGs along with the new experiment files.
- `data/` holds 51 paid runs ($33.20 recorded). They are: the 36-run grid from 2026-12-11; six
  long comparison runs at chunk 1,470 and 12,000; three reply-limit pairs; and the three
  idle-break runs from 2026-12-12. The README covers all four groups. Nobody has run `5m`, effort
  `low` (apart from one Haiku `miss` run) or Opus `max` `miss`.
- The `ANTHROPIC_API_KEY` exported in the owner's shell returns `401 invalid x-api-key`, and an
  exported key wins over `.env`. Ask the owner which key to bill before a paid run. On 2026-12-12
  the owner gave a different key in the chat; a free Models API call accepted it. Pass it inline,
  never store it.
- `presentation/` holds one talk deck, for Go's present tool:
  `presentation/cache-invalidation-priced.slide`, served with
  `go -C presentation tool present -notes -play=false`. Branch `go-present-deck` added it and was
  merged into `main` and pushed on 2026-12-14. Its figures come from `README.md` alone, so it
  says 51 runs and $33.20; `data/` holds 55 runs ($39.35) because the README leaves out the four
  Fable 5.2 comparison runs from 2026-12-12 ($6.16). A same-day rework at the owner's request
  brought it to 13 slides (see `[Unreleased]`). Headless Chrome screenshots of all 13 were
  checked for fit.
- The PowerPoint version of the talk (branch `presentation`, merged 2026-12-13) was removed on
  2026-12-14 at the owner's request; branch `remove-pptx-deck` was merged into `main` and pushed
  the same day. Its builder, checker and
  deck are in git history: `git show a8eb206:presentation/build_deck.py`.

### Waiting on the project owner

**More paid runs, if the owner wants them.** Don't run any without the owner's explicit
go-ahead, and never open `.env`. The README's "What to do" section ends with what the runs leave
out. Its `5m` figures are computed, not measured: `scripts/run_all_modes.sh` with the defaults
(about $0.35 to $0.50) would measure them. Total cost should rank 5m < 1h < none < miss. The shell
exports `CLAUDE_EFFORT`, which wins over `.env`.

### Known issues

The final review found these minor issues. The owner decides whether to fix them, so don't fix one
unless asked.

- A `CHUNK_SIZE` from 1 to 48 can cut whitespace-only passages out of this book. The API probably
  rejects those with a 400, so the run fails partway. Possible fix: wrap each passage in a fixed
  label such as `Passage {n}:`, or set a minimum chunk size.
- SIGTERM and SIGHUP (`kill`, closing the terminal) end the process before it finishes the file,
  which then says `running` forever.
- `load_config` accepts any effort for any model, so `xhigh` on `claude-opus-4-6` or
  `claude-sonnet-4-6` fails on the first request.
- No test sends a request through the real SDK, because `FakeMessages.create` accepts any keyword.
  A test that drives `anthropic.Anthropic` through an `httpx2.MockTransport` would catch SDK
  parameter changes and check the byte-stable prefix end to end.
- At effort `max`, Claude Haiku 5.5 used 13,289 of `max_tokens=16000` on one request. A longer
  reply would stop the run with `stop_reason` `max_tokens`. Raising `max_tokens` changes
  `runner.REQUEST_SETTINGS`.

### Rules that keep the experiment valid

`AGENTS.md` has the full list. These are the easiest to break:

- Ask before any paid run. Never read, print or commit `.env`.
- In the cached modes, request *n* must be a byte-for-byte prefix of request *n+1*. Only `miss`
  changes anything, and only the session id on the first line of the system prompt.
- One `cache_control` marker per request, on the newest user block. Never replay thinking blocks.
- Copy prices from the pricing page and update `PRICING_AS_OF`. Bump `SCHEMA_VERSION` whenever the
  experiment file changes.

## [Unreleased]

### Removed

- The PowerPoint deck, at the owner's request: only the Go present deck stays. Gone are
  `presentation/build_deck.py`, `presentation/check_deck.py`,
  `presentation/cache-invalidation-priced.pptx` and `presentation/assets/prompt-caching-prefix.png`
  (the 3× raster only the PowerPoint deck used; the Go deck shows the SVG).
  `git show a8eb206:presentation/<file>` recovers any of them. No code changes, no paid runs.

### Changed

- The Go present deck, reworked at the owner's request, now has 13 slides. Slide 2 shows only
  the Karlton picture, enlarged to 951×560, with the credit in the notes. "Every turn pays for
  the whole history again" moved after "Cache invalidation in practice" and gained a price table
  (input, both cache writes, cache read and output for Fable 5.2, Opus, Sonnet and Haiku 5.5). A
  new slide, "When the cache gets invalidated", puts the README's lists of Claude Code actions
  that miss or keep the cache on screen. Another new slide, "Every reply comes back as input",
  shows the context-window diagram from Claude's docs (`presentation/assets/context-window.svg`)
  before the output slide. "What to do on Monday" is gone, and its notes moved to the
  invalidation and lunch-break slides. `README.md`'s price table gained the Fable 5.2 row the
  deck quotes.
- `cache-demo-plot` is gone: its code moved to
  `.claude/skills/plotting-experiment-costs/scripts/plot_costs.py`, a standalone uv script (run it
  with `uv run` from the repository root), and `SKILL.md` next to it holds the chart style guide.
  The graphs it draws are byte-identical. The idle-break chart moved from `plot.py` to
  `src/cache_demo/idle_chart.py`. Known issue: `cumulative_cost_all.png` has more runs than its
  one-column legend can show, so entries at the top and bottom are clipped.

### Added

- `presentation/cache-invalidation-priced.slide`: the talk for Go's present tool, in 12 slides
  counting the title and "Thank you" slides present generates. It opens with Phil Karlton's
  "two hard things" picture (`presentation/assets/2-hard-things.jpg`, from karlton.org), then
  shows the seven pictures `README.md` embeds, in README order, with the figures in speaker
  notes. `presentation/go.mod` pins present to golang.org/x/tools v0.49.0, the newest release that
  builds with Go 1.25, so `go -C presentation tool present -notes -play=false` serves the deck at
  http://127.0.0.1:3999/cache-invalidation-priced.slide. present runs in `presentation/`, so it
  never serves `.env`; `presentation/images` links to `../images` for the charts. No code
  changes, no paid runs.

- `presentation/`: "Cache invalidation, priced", a talk for engineers who use Claude Code or the
  API. `build_deck.py` (a uv script using python-pptx) writes `cache-invalidation-priced.pptx`:
  15 main slides built on five measured showcases, then 7 backup slides, each with speaker notes.
  It reads the run count, the total and the data for two native charts from `data/`, and stops if
  `data/` no longer matches the README figures the slides quote. `check_deck.py` checks the deck
  against `README.md`: the slide count, Phil Karlton's quote, every README picture, titles,
  notes, slide edges and minimum font size. `assets/` holds the two README pictures that are
  hosted elsewhere. No code changes, no paid runs.

- `caching.md`: Claude's prompt caching docs, fetched on 2026-12-12, checked against the runs in
  `data/`. It covers why the cache is needed, what it holds (the KV cache of the prompt prefix),
  the session layout, how each turn adds to a session, how effort changes session length, and
  each model's prices. One measured result: `cache-demo` sessions grow by 408–418 tokens per
  turn at every effort, because thinking is never sent back. One projection: sending thinking
  back would make an Opus `max` session grow 5.4 times faster and cost 41% more. No code
  changes, no paid runs.

- `cache-demo-idle-break` (`idle_break.py`): the lunch break, measured. It runs three paid
  sessions with the same settings: no-break; keep, where the session id changes after turn B so
  turn B+1 writes the whole history again; and compact, where one summary request on the warm
  cache runs first and the summary then replaces the history. Every other request must read
  everything cached before it. The command ends with the comparison table, the measured summary
  request and a chart. `--compare` redraws both from saved runs for free.
- Three idle-break runs in `data/` from 2026-12-12 ($10.62) and their chart. `findings.md`
  compares them with the projection.
- `iter_chunks(..., repeat=True)` starts the text again when it ends, so long sessions keep full
  chunks.

- `cache-demo-idle-projection` (`idle_projection.py`): what a lunch break costs a long cached
  session, with and without compacting first. It re-prices one completed `5m`/`1h` run from
  `data/` as no-break, keep (the cache expires after turn B and turn B+1 writes its whole
  prompt) and compact (a summary request on the warm cache before the break, after which the
  session restarts from the first prompt plus the summary). It prints a table and the break-even
  summary size, and saves a two-panel chart (`plot.build_idle_break_figure`) to `images/`. Free,
  no API calls, nothing written to `data/`. `findings.md` has the projected numbers.

- `cache-demo-reply-limit` (`reply_limit.py`): the same conversation twice, `bounded` then
  `unbounded` replies, under a forced 1-hour cache with `require_cache_hits=True`, then a
  side-by-side table (words per reply, output tokens per request, cache reads and writes, costs)
  and the unbounded/bounded ratios. `CHUNK_SIZE` defaults to 1,470 so the first request can be
  cached. The unbounded run is skipped if the bounded one doesn't complete.

- `REPLY_LIMIT` (`bounded` by default, or `unbounded`) picks the system prompt. `bounded` is the
  original one-sentence, 25-word prompt, byte for byte; `unbounded` drops the length limit. Files
  move to `schema_version` 2: `environment.reply_limit`, the template actually used, and the reply
  limit in the file name. `cache-demo-report` gains a `reply` column and compares each run with the
  `none` run of the same reply limit; `cache-demo-plot` appends `_unbounded` to those labels and
  draws them with dots. Both still read version-1 files, as `bounded`.

- The runner flags cache misses. In `5m` and `1h` mode, a request that reads fewer tokens than
  the previous request read and wrote carries a `cache miss at iteration N: …` note. With
  `run_experiment(..., require_cache_hits=True)` that miss stops the run instead, and so does a
  first request that writes nothing to the cache. This settles the known issue "Nothing flags a
  cached run that reads 0 tokens after the previous request wrote some."

- `03b01e4` 36 experiment files in `data/` from paid runs on 2026-12-11.
- `f6f1f9b` `cache-demo-plot` (`plot.py`): running cost per iteration as one PNG per effort level
  plus one with every run, written to `images/`. Each legend label reads `model_effort_cachemode`;
  color shows the model, shade the effort and line style the cache mode, on a log cost axis.
  `matplotlib` is now a dependency.
- `b01d667` The six graphs of the 36 runs in `images/`.
- `b89140d` `findings.md`: the setup, the full cost table and the conclusions.

### Changed

- `README.md` is now one narrative of prompt-cache optimization, about 2,300 words: why a long
  conversation needs a cache, what the cache stores (the prefill), Claude Code's session layout and
  what breaks the cache, the experiment, a bigger model with a cache against a smaller one without,
  controlling output, the lunch break, and choosing and checking the TTL. It folds in `findings.md`
  and `caching.md`, covers two of the three model comparisons and the three reply-limit pairs for
  the first time, and embeds the prefix diagram from Claude Code's prompt caching page and the KV
  cache figure from NVIDIA's inference optimization post. Settings and exit codes now live in
  `cache-demo --help`, the file format in `AGENTS.md`. This settles three known issues about README
  text: the iteration-1 note "in every mode", the "Whatever happens" sentence, and the missing
  advice on when 1-hour caching pays off.

- `images/` keeps only the measured idle-break chart. The two projection charts are gone, and the
  README no longer shows one.

- Experiment files move to `schema_version` 3. Each entry has a `kind` (`turn` or `compaction`).
  `summary.requests` counts every request, and `iterations_completed` counts turns. Drivers can
  add an environment block, a name tag and a note. The report groups idle-break runs per break
  point (`1h:keep`), and the graphs place a compaction request halfway between turns. Both still
  read versions 1 and 2.
- The idle-break charts draw no-break blue, keep red and compact green, as the owner asked.

- `d90f3c0` The README's rough cost now uses measured figures; the default `miss` run costs about
  $0.21, not $0.15. `architecture.md` says which predictions the runs confirmed. Both note that
  Claude Haiku 5.5 cache reads cost 0.1x the input price.

### Removed

- `findings.md` and `caching.md`, now part of the README. `git show 739ece4:findings.md` and
  `git show 739ece4:caching.md` keep their full tables, and `uv run cache-demo-report` rebuilds
  the comparison table from `data/`.

## [0.1.0] - 2026-12-11

The first version, built from an approved plan, test-first, one logical change per commit.

### Added

- `3d292dd` The source text, `alice_in_wonderland.txt` (148,574 characters), as provided.
- `89a87a0` A uv project on Python 3.12 with `anthropic>=2.20,<3` and pytest. `.env.example` ships
  with an empty key so the settings check catches a missing one, and `.gitignore` keeps `.env` out
  of git.
- `5fe0cff` Settings from environment variables (`config.py`). Every problem shows up in one error
  before any request goes out, blank values mean "use the default", and the key stays out of
  `repr`.
- `773873e` A reader that yields fixed-size character chunks with their offsets (`chunks.py`), so
  each record can say which part of the book its request carried.
- `a9b0018` The price table and cost calculation (`pricing.py`): rates per model, minimum cacheable
  lengths, the split between 5-minute and 1-hour writes, Claude Haiku 5.5's long-prompt tier, and a
  no-cache baseline for every request.
- `53495cf` The four cache modes and request building (`cache_modes.py`). One marker sits on the
  newest user block. The session id on the system prompt's first line stays fixed for a run, or
  changes with every request in `miss`.
- `5e971e2` Self-contained experiment files (`recorder.py`), rewritten atomically after every
  iteration so an interrupted run still leaves valid JSON.
- `2da47db` The run loop and the `cache-demo` command (`runner.py`, `cli.py`, `python -m
  cache_demo`): adaptive thinking with the chosen effort, text-only history, one console line per
  iteration, and exit codes 0, 1, 2 and 130.
- `cafaf45` `cache-demo-report`, a comparison table grouped by settings, with the modes in the
  order none, 5m, 1h, miss.
- `808bd5e` `scripts/run_all_modes.sh`, which runs all four modes with the same settings and then
  the report.
- `e0143c5` `README.md`: the modes, quickstart, settings, cost math, how to read the results, and a
  cost estimate.
- `a3ac214` `AGENTS.md` and `CLAUDE.md`, so coding agents know the commands and the rules.
- `ce966fb` `architecture.md`, explaining the design choices.
- This changelog, with the hand-off above.

### Fixed

- `3de9c1a` uv's `--env-file` never overrides a variable the shell already sets, even an empty one.
  An exported `ANTHROPIC_API_KEY` therefore wins over the key in `.env` and gets billed, and an
  exported empty one produced a "not set" error although `.env` held a key. The missing-key error,
  `README.md` and `AGENTS.md` now explain the precedence.

### Decisions

The project owner made these:

- Python with uv.
- Three extras beyond the core request: the comparison report, the run-all-modes script and the
  README.
- A refusal gets recorded and stops the run. No server-side fallback.
- `miss` writes with the 1-hour TTL, so every miss pays the 2x write price.
- Commits go straight to `main`, one logical change each.

Made during implementation, each with its reason and its cost if wrong:

| Decision | Reason | Cost if wrong |
|---|---|---|
| `load_config` takes the known model ids as a parameter | config landed before the price table; the CLI passes `PRICING.keys()` | none |
| An unexpected exception marks the file `failed`, then re-raises | a crashed run must not stay `running` | a crash reads as `failed` |
| Exit codes: failed 1, interrupted 130 | the plan named only stopped (1) and bad settings (2); 130 is the Ctrl-C convention | scripts expecting other codes need changes |
| A missing book exits 2 with "run it from the repository root" | paths are relative to the working directory | none |
| The client receives the validated, whitespace-trimmed key | the SDK's own lookup would read the raw variable | none |
| Blank text blocks stay out of replayed replies | the API rejects empty text blocks | none |
| "vs none" divides by the latest completed `none` run in the group, for runs with as many iterations | repeated sweeps share a group; partial runs aren't comparable | a different reference run |
| The report takes an optional folder, exits 1 when it finds no runs, and skips unrelated JSON | works on other folders; fails clearly in scripts | none |
| The sweep passes `--env-file .env` to uv instead of sourcing the file | one `.env` parser everywhere; each run's `CACHE_TTL` still wins (checked) | none |
| A run exiting 1 doesn't end the sweep; exit 2 or 130 does | one transient failure shouldn't cost the rest of the comparison | a sweep with a failing mode still pays for the others |
| CLI and sweep-script tests get their own files; the script runs against a stub `uv` | one test file per module; tests stay offline | none |
| The README quotes $0.30 to $0.60 per sweep, where the plan said $0.35 to $0.60 | a token model puts the low end near $0.29 | the low end is off by a few cents |
| The final review ran on Opus | the request to Fable hit a quota limit (429) | Opus may miss what Fable would catch |

The reviewer set aside ten points, and all ten stand: no Windows support for the bash script; SDK
retries can't be costed; no refusal fallback; Fable and Mythos access errors land as `failed`; a
hand-edited file with wrong field types crashes the report; "vs none" can compare across sweeps; no
fsync before the rename; session-id collisions are negligible; prompt wording doesn't matter for
cost; the tests import the SDK's `httpx2` directly.

### Verification

- Checked offline: the 109 tests; `cache-demo --help` without a key; exit code 2 for a missing key
  or an unknown model, before any request; uv's `--env-file` precedence for set and for empty
  variables; the sweep script under macOS's bash 3.2.
- The final reviewer drove `run_experiment` through a real `anthropic.Anthropic` client with a
  mocked transport. It reports that the SDK sends exactly `model`, `max_tokens`, `system`,
  `messages`, `thinking` and `output_config`; that each cached request repeats the previous one
  byte for byte; that `miss` changes only the session-id line; and that `_request_id` comes from
  the `request-id` header. It also matched every price against the live pricing page.
- Not checked: anything that needs a real request, including token counts, cache behavior in
  practice, and the README's cost estimates.
- Review verdict: ready to merge, with no critical or important findings. One of its 8 minor
  findings became the fix in `3de9c1a`; the other seven appear under Known issues.
