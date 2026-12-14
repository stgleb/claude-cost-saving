# cache-demo: prompt caching on Claude, measured

`cache-demo` sends *Alice's Adventures in Wonderland* to Claude one passage at a time in a single
growing conversation and records what every request costs. We ran it 51 times on 2026-12-11 and
12 across Claude Opus 5.5, Sonnet 5.5 and Haiku 5.5, for $33.20, to measure what prompt caching
saves and what a miss costs. Measured figures come from the run files in `data/`; figures derived
from their token counts say "computed". Prices are from the
[pricing page](https://platform.claude.com/docs/en/about-claude/pricing) as of 2026-12-11. To
repeat a run, see [Run it yourself](#run-it-yourself).

## Why a long conversation needs a cache

The API keeps no state between requests. Each turn
[sends the whole conversation again](https://platform.claude.com/docs/en/build-with-claude/context-windows),
and the model processes all of it again. Output turns into input: the reply to turn *n* goes back
as history in request *n*+1, so you pay for it once as output and again as input on every later
turn. In total, our 20-turn runs sent 10.6 times their last prompt, the 50-turn runs 25.4 times.

A cache charges a token once to write it, then a fraction per read (USD per million tokens):

| Model | Input | 5-minute write | 1-hour write | Cache read | Output |
|---|---|---|---|---|---|
| Fable 5.2 | 8.00 | 10.00 | 16.00 | 0.20 | 40.00 |
| Opus 5.5 | 4.00 | 5.00 | 8.00 | 0.20 | 20.00 |
| Sonnet 5.5 | 2.00 | 2.50 | 4.00 | 0.10 | 10.00 |
| Haiku 5.5 | 0.10 | 0.125 | 0.20 | 0.01 | 0.50 |

A 5-minute write costs 1.25 times the input price and pays for itself after one read; a 1-hour
write costs twice the input price and needs two. On Opus, a token added at turn 25 of 50 costs
$104 per million over the session without a cache and $13 with the 1-hour cache (computed). The
50-turn lunch-break session below cost $3.34; without cache reads, the same tokens would cost
$22.96 (computed).

## What the cache stores: the prefill

A request runs in two phases. In *prefill*, the model reads the whole prompt and computes a key
and a value for every token at every layer, each depending on the tokens before it. The whole
prompt is known up front, so the model processes all its tokens at once, in large matrix-matrix
multiplications that saturate the GPU's compute. That makes prefill the compute-heavy phase, and
its work grows with prompt length. In *decode*, the model writes the reply one token at a time.
Each step multiplies one new query against the stored keys and values, a matrix-vector product
bound by memory bandwidth. The *KV cache* holds those keys and values, so the model computes them
once per token:

![KV caching: prefill computes keys and values for all prompt tokens and stores them in cache memory; each decode step computes them for one new token and restores the rest from the cache](https://developer-blogs.nvidia.com/wp-content/uploads/2023/11/key-value-caching_.png)

*Figure from NVIDIA's [Mastering LLM Techniques: Inference Optimization](https://developer.nvidia.com/blog/mastering-llm-techniques-inference-optimization/).*

Prompt caching keeps the keys and values of a prompt prefix after the request ends. A request
that starts with the same prefix skips prefill for it and pays the read price instead. The cache
holds only input: the reply comes out of decode, and it enters the cache when the next request
sends it back. One changed byte invalidates everything after it. An entry belongs to one model,
expires 5 minutes or 1 hour after its last use, and needs at least 512 tokens on the 5.5 models
([Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)).

## Session layout and what breaks the cache

The API reads a request as tools, then system, then messages. Claude Code fills that order in
three layers, the least changing first
([How Claude Code uses prompt caching](https://code.claude.com/docs/en/prompt-caching)):

| Layer | Content | Changes when |
|---|---|---|
| System prompt | Core instructions, tool definitions | The set of loaded tool definitions changes |
| Project context | CLAUDE.md, auto memory, unscoped rules | Session starts, or after `/clear` or `/compact` |
| Conversation | Your messages, Claude's responses, tool results | Every turn |

![Four turns: each reads the previous request from cache, until a changed system prompt on turn 4 reprocesses everything](https://mintcdn.com/claude-code/_xqph1dUOslCOwsj/images/prompt-caching-prefix-dark.svg?w=2500&fit=max&auto=format&n=_xqph1dUOslCOwsj&q=85&s=5d25bb3004386308a3545d120fcc3eb4)

*Diagram from [How Claude Code uses prompt caching](https://code.claude.com/docs/en/prompt-caching).*

`cache-demo` has a short system prompt, no tools or project context, and a conversation of
passages and replies with one cache marker on the newest passage. Change one layer and the next
request recomputes it and every layer after it. In Claude Code, these actions make the next turn
miss part or all of the cache:

- switching models, including `opusplan` toggles, skills that set a model, and automatic fallback;
- changing effort, except on Fable 5.1 or later and the 5.5 models with an API key or a
  subscription;
- turning fast mode on or off;
- adding or removing tools that load upfront, such as connecting an MCP server, enabling a plugin
  that brings one, or denying a whole tool (tool search, the default, keeps the list fixed);
- `/compact`, which replaces the history with a summary;
- removing the oldest images and PDFs once a request would pass the limit;
- upgrading Claude Code, when the new version changes the system prompt or tools.

Editing files or CLAUDE.md mid-session, changing permission mode or output style, invoking skills
or commands, `/recap`, `/rewind` and spawning subagents keep the cache.

## The experiment

Every mode sends the same conversation. The modes differ in the cache marker and in the system
prompt's first line, a random session id:

| `CACHE_TTL` | The request carries | The prompt costs |
|---|---|---|
| `none` | no marker | every token at the input price |
| `5m` | a marker on the newest message | reads at 0.05x (Haiku 0.1x), new tokens written at 1.25x |
| `1h` | the same marker, `ttl: "1h"` | the same reads, writes at 2x |
| `miss` | the `1h` marker, a new session id each turn | the whole prompt at 2x, every turn |

The grid crossed the three models with efforts `medium`, `high`, `xhigh` and `max` and modes
`none`, `1h` and `miss`: 36 runs of 20 turns with 1,024-character passages, for $9.47. It skips
Opus `max` `miss`, adds one Haiku `low` `miss` run, and has no `5m`. All 720 requests ended with
`end_turn`. Follow-ups: reply-limit pairs ($4.06), model comparisons ($9.04) and three
lunch-break runs ($10.62).

## A bigger model with a cache, or a smaller one without

Three pairs of longer runs set a pricier model with a working `1h` cache against a cheaper model
that missed on every turn:

| With a cache | Without | Passage (characters) | Turns | With | Without | Cached run cheaper from |
|---|---|---|---|---|---|---|
| Opus `xhigh` `1h` | Sonnet `medium` `miss` | 1,470 | 30 | $0.423 | $1.095 | turn 9 |
| Opus `xhigh` `1h` | Haiku `medium` `miss` | 12,000 | 45 | $2.912 | $3.673 | turn 38 |
| Fable 5.2 `high` `1h` | Opus `high` `miss` | 12,382 | 12 | $1.023 | $2.915 | turn 3 |

In `miss` mode each turn writes its whole, growing prompt at twice the input price, so the
running cost curves up. Haiku's prompt passed 100,000 tokens at turn 23, where Haiku 5.5 starts
billing the whole request at five times its base rates. These runs pit a working cache against a
broken one: with its cache, Haiku `medium` `1h` was the cheapest grid run at $0.0031, about 400
times below Opus `max` `none` ($1.24).

![Opus xhigh 1h vs Sonnet medium miss: Opus cheaper from turn 9](images/compare_opus-xhigh-1h_vs_sonnet-medium-miss_chunk1470.png)

![Opus xhigh 1h vs Haiku medium miss, 12,000-character passages: Opus cheaper from turn 38](images/compare_opus-xhigh-1h_vs_haiku-medium-miss_chunk12000loop.png)

The third pair read the whole book in 12 Claude Code-sized turns of about 4.6K tokens each.
Fable 5.2 costs twice as much as Opus 5.5 per token, yet with its cache it cost a third as much.
Each Fable request wrote only the new passage and read the rest at $0.20 per million tokens, so
it stayed at $0.07–0.10. Each Opus request wrote its whole prompt again at $8 per million, so by
turn 12 it cost $0.44. Without the cache, Fable would have paid $2.91, about what Opus paid.

![Fable 5.2 high 1h vs Opus 5.5 high miss, the whole book in 12 turns: Fable cheaper from turn 3](images/compare_fable-high-1h_vs_opus-high-miss_chunk12382.png)

## What the cache saved

Effort moved the prompt bill by 2.1% or less, so a 20-turn run's prompt cost depends on the model
and the mode:

| Model | `none` | `1h` | `miss` | `1h` saves | `miss` adds |
|---|---|---|---|---|---|
| Opus 5.5 | $0.350–0.352 | $0.0842–0.0844 | $0.696–0.701 | 76% | 99% |
| Sonnet 5.5 | $0.175–0.177 | $0.0419–0.0428 | $0.348–0.352 | 76% | 99% |
| Haiku 5.5 | $0.0087–0.0088 | $0.0025 | $0.0173–0.0175 | 71% | 99% |

In a `1h` run, cache reads supplied 90% of the prompt tokens. Haiku saves less because its reads
cost 0.1 times the input price, against 0.05 for Opus and Sonnet. `miss` paid 1.98 to 1.99 times
what `none` paid for the prompt. Total cost ranked `1h` < `none` < `miss` in all 11 cells that
ran the three modes.

## Output: the part the cache can't touch

Output, thinking included, never comes from the cache.
[Effort](https://platform.claude.com/docs/en/build-with-claude/effort) sets how much the model
thinks, so higher effort leaves the cache a smaller share of the bill:

| Effort | `1h` vs `none` | `miss` vs `none` |
|---|---|---|
| `medium`, `high` | 0.28x–0.35x | 1.82x–1.96x |
| `xhigh` | 0.36x–0.50x | 1.74x–1.91x |
| `max` | 0.66x–0.89x | 1.27x–1.57x |

`medium` and `high` wrote about as much: 137 output tokens per request on Opus and 58 on Sonnet,
averaged over both. `xhigh` raised that to 392 and 216. Haiku stayed under 140 until `max`, then
wrote about 3,400.

`cache-demo` sends back reply text alone, so sessions grew 408–418 tokens per turn at every
effort. Sending the
[thinking](https://platform.claude.com/docs/en/build-with-claude/thinking#thinking-and-the-context-window)
back as well would make an Opus `max` session grow 5.4 times faster and cost 41% more (computed).

Reply length adds output too. Three pairs of Opus `1h` runs with 1,470-character passages set
`bounded` replies (at most 25 words) against `unbounded` ones. At `medium`, 10 turns cost $0.092
with 24-word replies and $0.156 with 209-word replies
([chart](images/compare_opus-medium-1h_bounded_vs_unbounded_chunk1470.png)). At `max` they cost
$0.447 and $1.115, as output rose from 1,978 to 5,148 tokens per request, most of it thinking. A
20-turn `unbounded` `max` run stopped at turn 8, when one request spent all 16,000 `max_tokens`
and returned no text.

![Opus max, 1h: bounded replies vs unbounded replies, which stopped at turn 8](images/compare_opus-max-1h_bounded_vs_unbounded_chunk1470.png)

## A lunch break: compact while the cache is warm

Three paid runs played out a 50-turn Opus `xhigh` `1h` session with 12,000-character passages
that loses its cache after turn 25, as a lunch break past the TTL would:

| Variant | At the break | Total | vs no-break |
|---|---|---|---|
| no-break | nothing | $3.34 | 1.00x |
| keep | turn 26 writes the whole history again | $4.20 | 1.26x |
| compact | a summary made on the warm cache replaces the history | $3.08 | 0.92x |

Keep's turn 26 wrote 114,580 tokens for $0.92, against $0.06 on a warm cache. Compact's summary
request read 110,365 cached tokens for $0.02 and cost $0.19 in all, $0.16 of it for 8,212 output
tokens: 3,048 of thinking and a 2,364-word summary, where we asked for 1,500 words. Turn 26 then
sent 9,428 tokens, and compact's running total dropped below no-break's at turn 37. Compacting
cost 27% less than keeping the history and 8% less than no break. `cache-demo-idle-projection`
reproduces these totals within 1.2% and finds compacting cheaper than keeping while the summary
stays under about 40,500 tokens (computed). Claude Code's `/compact` works the same way: on a
warm cache its summary request reads the history from the cache, and after a break past the TTL
it processes the whole history again.

![Measured: a lunch break after turn 25 of 50](images/idle_break_measured_claude-opus-5-5_xhigh_1h_chunk12000_turns50_break25.png)

## Choosing and checking the TTL

Pick the TTL from the gap between requests: `5m` under 5 minutes, `1h` up to an hour
([docs](https://platform.claude.com/docs/en/build-with-claude/prompt-caching#1-hour-cache-duration)).
Claude Code's main conversation gets `1h` on a subscription within plan usage and `5m` otherwise;
`CLAUDE_CODE_PROMPT_CACHE_TTL` overrides it. Claude Code reports cache writes under
`ephemeral_1h_input_tokens` or `ephemeral_5m_input_tokens`:

```bash
claude -p "hello" --output-format json | jq .usage.cache_creation
```

## What to do

- Keep each request a byte-for-byte prefix of the next, and mark the newest block.
- Pick the model and effort when the session starts.
- Choose the TTL from the gap between requests.
- Compact before a break past the TTL. In Claude Code, `/rewind` drops a dead end and lands on a
  cached prefix.
- Set reply length and effort per task: the cache can't discount output.
- Leave headroom under `max_tokens`. Haiku `max` used 13,289 of 16,000 on one request.
- Check `cache_read_input_tokens` after changing how you build prompts. A broken prefix raises no
  error; the bill grows.

Not covered here: the `5m` TTL, gaps over 5 minutes, time to first token, tools, images, several
cache markers, replayed thinking, and repeat runs per grid cell.

## Run it yourself

You need [uv](https://docs.astral.sh/uv/) (or plain `pip`) and a Claude API key from the
[Claude Console](https://platform.claude.com/). Every run calls the API and costs money. If your
shell exports a key, the run uses and bills that key instead of the one in `.env`.

```bash
uv sync
cp .env.example .env                              # add your key after ANTHROPIC_API_KEY=
uv run --env-file .env cache-demo                 # one run with the defaults
CACHE_TTL=miss uv run --env-file .env cache-demo  # shell variables win over .env
scripts/run_all_modes.sh                          # none, 5m, 1h and miss, then the report
uv run --env-file .env cache-demo-reply-limit     # bounded vs unbounded replies
uv run --env-file .env cache-demo-idle-break      # the lunch break: three runs, ~$10.50
uv run cache-demo-idle-projection                 # free: the lunch break, priced from a saved run
uv run cache-demo-report                          # free: compare every run in data/
uv run .claude/skills/plotting-experiment-costs/scripts/plot_costs.py  # free: redraw images/
uv run cache-demo --help                          # every setting and exit code
```

Without `uv`, use the generated `requirements.txt` (run `uv export --no-dev --no-hashes
--no-emit-project --format requirements-txt -o requirements.txt` again after changing
dependencies in `pyproject.toml`, so it stays in sync with `uv.lock`; `requirements-dev.txt` adds
`pytest`):

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && pip install .   # or requirements-dev.txt, to also run pytest
cache-demo --help
```

With the defaults (Opus 5.5, effort `low`, `5m`, 1,024-character passages, 10 iterations,
`bounded` replies), expect about $0.04–0.07 per run with `1h` (a cent less with `5m`),
$0.10–0.13 with `none`, $0.19–0.21 with `miss`, and $0.35–0.50 for a full sweep.

Each run writes `data/<UTC time>_<model>_<effort>_<ttl>_<reply limit>_chunk<N>_iter<N>_<run id>.json`
and rewrites it after every iteration, so an interrupted run still leaves valid JSON; `AGENTS.md`
lists its fields. The plotting script also draws efforts [`low`](images/cumulative_cost_low.png),
[`medium`](images/cumulative_cost_medium.png) and [`xhigh`](images/cumulative_cost_xhigh.png), and
[every run at once](images/cumulative_cost_all.png).

`uv run pytest` runs the tests offline. `AGENTS.md` holds the code map and rules,
`architecture.md` the design, and `CHANGELOG.md` the history.
