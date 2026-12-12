# Findings

On 2026-12-11 we ran `cache-demo` 36 times across Claude Opus 5.5, Sonnet 5.5 and Haiku 5.5, four
effort levels and three cache modes. Together the runs cost $9.47. This document records what they
showed. The raw files sit in `data/`, and `uv run cache-demo-report` rebuilds the comparison table
from them.

## Setup

Every run used the same workload: *Alice's Adventures in Wonderland* in 1,024-character chunks, 20
iterations, one growing conversation. Fixed request settings: `max_tokens=16000`, adaptive
thinking, non-streaming `messages.create`, anthropic SDK 2.20.0. Prices came from
`src/cache_demo/pricing.py` (as of 2026-12-11), in USD per million tokens:

| Model | Input | 1h write | Cache read | Output |
|---|---|---|---|---|
| Opus 5.5 | 4.00 | 8.00 | 0.20 | 20.00 |
| Sonnet 5.5 | 2.00 | 4.00 | 0.10 | 10.00 |
| Haiku 5.5 | 0.10 | 0.20 | 0.01 | 0.50 |

The grid covered three models, efforts `medium`, `high`, `xhigh` and `max`, and modes `none`, `1h`
and `miss`. We skipped Opus `max` `miss` and added one Haiku `low` `miss` run. Nobody ran `5m`, and
each cell has one run. The runs started between 15:52 and 16:40 UTC.

Every run completed 20 of 20 iterations with `stop_reason` `end_turn`. We checked each file by hand:

- `1h` runs: one session id, no 5-minute writes, and an unbroken cache chain (each request read
  exactly what the previous one had read plus what it wrote).
- `miss` runs: 20 session ids and zero cache reads.

## Results

Cost in USD for 20 iterations. "Prompt" is everything except output tokens; output includes
thinking. "vs none" divides the total by the `none` run with the same model and effort.

| Model | Effort | Mode | Total | Prompt | Output | vs none | Output tokens/request |
|---|---|---|---|---|---|---|---|
| Opus | medium | none | 0.4063 | 0.3518 | 0.0545 | 1.00x | 136 |
| Opus | medium | 1h | 0.1279 | 0.0842 | 0.0438 | 0.31x | 109 |
| Opus | medium | miss | 0.7512 | 0.6993 | 0.0519 | 1.85x | 130 |
| Opus | high | none | 0.4231 | 0.3521 | 0.0710 | 1.00x | 178 |
| Opus | high | 1h | 0.1218 | 0.0843 | 0.0375 | 0.29x | 94 |
| Opus | high | miss | 0.7706 | 0.7008 | 0.0697 | 1.82x | 174 |
| Opus | xhigh | none | 0.4909 | 0.3498 | 0.1411 | 1.00x | 353 |
| Opus | xhigh | 1h | 0.2472 | 0.0843 | 0.1629 | 0.50x | 407 |
| Opus | xhigh | miss | 0.8621 | 0.6961 | 0.1660 | 1.76x | 415 |
| Opus | max | none | 1.2410 | 0.3520 | 0.8890 | 1.00x | 2,222 |
| Opus | max | 1h | 0.8209 | 0.0844 | 0.7365 | 0.66x | 1,841 |
| Sonnet | medium | none | 0.1890 | 0.1771 | 0.0119 | 1.00x | 59 |
| Sonnet | medium | 1h | 0.0549 | 0.0428 | 0.0121 | 0.29x | 61 |
| Sonnet | medium | miss | 0.3633 | 0.3519 | 0.0115 | 1.92x | 57 |
| Sonnet | high | none | 0.1883 | 0.1767 | 0.0116 | 1.00x | 58 |
| Sonnet | high | 1h | 0.0533 | 0.0423 | 0.0110 | 0.28x | 55 |
| Sonnet | high | miss | 0.3632 | 0.3517 | 0.0114 | 1.93x | 57 |
| Sonnet | xhigh | none | 0.2202 | 0.1755 | 0.0447 | 1.00x | 223 |
| Sonnet | xhigh | 1h | 0.0957 | 0.0422 | 0.0535 | 0.43x | 268 |
| Sonnet | xhigh | miss | 0.3823 | 0.3509 | 0.0314 | 1.74x | 157 |
| Sonnet | max | none | 0.3256 | 0.1747 | 0.1509 | 1.00x | 755 |
| Sonnet | max | 1h | 0.2229 | 0.0419 | 0.1810 | 0.68x | 905 |
| Sonnet | max | miss | 0.5116 | 0.3476 | 0.1639 | 1.57x | 820 |
| Haiku | low | miss | 0.0179 | 0.0174 | 0.0005 | n/a | 52 |
| Haiku | medium | none | 0.0093 | 0.0088 | 0.0005 | 1.00x | 55 |
| Haiku | medium | 1h | 0.0031 | 0.0025 | 0.0006 | 0.33x | 55 |
| Haiku | medium | miss | 0.0181 | 0.0175 | 0.0005 | 1.94x | 54 |
| Haiku | high | none | 0.0094 | 0.0088 | 0.0006 | 1.00x | 60 |
| Haiku | high | 1h | 0.0033 | 0.0025 | 0.0008 | 0.35x | 81 |
| Haiku | high | miss | 0.0183 | 0.0175 | 0.0009 | 1.96x | 87 |
| Haiku | xhigh | none | 0.0098 | 0.0088 | 0.0010 | 1.00x | 103 |
| Haiku | xhigh | 1h | 0.0035 | 0.0025 | 0.0010 | 0.36x | 102 |
| Haiku | xhigh | miss | 0.0187 | 0.0174 | 0.0013 | 1.91x | 133 |
| Haiku | max | none | 0.0411 | 0.0087 | 0.0324 | 1.00x | 3,240 |
| Haiku | max | 1h | 0.0364 | 0.0025 | 0.0339 | 0.89x | 3,392 |
| Haiku | max | miss | 0.0522 | 0.0173 | 0.0348 | 1.27x | 3,484 |

## What we learned

### The prompt bill depends on model and cache mode alone

Each run sent 87,000 to 89,000 prompt tokens over its 20 requests. Effort changes the replies, and
the replies join the history, but they stay short enough that the prompt cost moved by 2.1% or
less across all four efforts:

| Model | none | 1h | miss | 1h saves | miss adds |
|---|---|---|---|---|---|
| Opus 5.5 | $0.350–0.352 | $0.0842–0.0844 | $0.696–0.701 | 76% | 99% |
| Sonnet 5.5 | $0.175–0.177 | $0.0419–0.0428 | $0.348–0.352 | 76% | 99% |
| Haiku 5.5 | $0.0087–0.0088 | $0.0025 | $0.0173–0.0175 | 71% | 99% |

In a `1h` run, 90% of prompt tokens came from cache reads and about 9.5% from 1-hour writes, the
new passage and reply of each turn. Haiku saves less than the other two because its cache reads
cost 0.1x the input price, against 0.05x for Opus and Sonnet. `miss` writes the whole prompt at
2x every time, so it doubles the prompt bill.

### Thinking tokens decide how much of the total caching can touch

Caching discounts the prompt and leaves output alone. At `medium` and `high`, output made up 5% to
17% of a `none` run's bill, and `1h` cut the total to 0.28x–0.35x. At `max`, output dominated:
Opus spent $0.74–0.89 on output against $0.08–0.35 on the prompt, and `1h` cut the total by 34% against the
`none` run. Haiku `max` `1h` cut it by 11%.

| Effort | 1h vs none | miss vs none |
|---|---|---|
| medium, high | 0.28x–0.35x | 1.82x–1.96x |
| xhigh | 0.36x–0.50x | 1.74x–1.91x |
| max | 0.66x–0.89x | 1.27x–1.57x |

### Effort: `medium` and `high` matched; the jump comes later

On this task each model wrote about as much at `high` as at `medium`. Opus and Sonnet started
thinking at `xhigh`: output per request rose from an average of 137 to 392 tokens on Opus and from
58 to 216 on Sonnet. Haiku stayed under 140 tokens per request through `xhigh`, then wrote about
3,400 at `max`, 30 times its `xhigh` average. At
`max`, Sonnet wrote the least (755–905 tokens per request) and Haiku the most.

The same prompts produced different amounts of thinking from run to run. Sonnet `xhigh` wrote 157,
223 and 268 tokens per request in its three runs, which sent the same passages. Read the output
column as one sample. The prompt column repeats to within a cent.

### Model choice versus caching

Opus `medium` with `1h` ($0.128) cost less than Sonnet `medium` without caching ($0.189), and
Sonnet `high` with `1h` ($0.053) cost less than half of Opus `high` with `1h`. The cheapest
run, Haiku `medium` `1h`, cost $0.0031. The most expensive, Opus `max` `none`, cost $1.24, 400
times as much.

### `5m` would have matched `1h` here for less

No single request took longer than 50 seconds (Haiku `max` `1h`, 49.8 s), so every read came well
inside a 5-minute window. A 5-minute TTL would have produced the same hits and charged 1.25x
instead of 2x on the 8,200–8,400 written tokens per run. That saves $0.025 per Opus run, $0.012 per
Sonnet run and $0.0006 per Haiku run. We computed this from the recorded write counts; no `5m` run
measured it. The 1-hour TTL earns its premium when your requests arrive more than 5 minutes
apart.

### Cache mechanics matched the documentation

- Iteration 1 sent 478–482 prompt tokens, under the 512-token minimum, and cached nothing. In the
  `1h` runs the runner flagged it with `no cache activity`.
- From iteration 2 on, each `1h` request left 4 uncached tokens, wrote the newest turn, and read
  everything before it. The cache hit ratio came to 0.90 for every `1h` run.
- Prompts grew to 8,212–8,414 tokens by iteration 20.

### Headroom under `max_tokens`

Haiku `max` `1h` used 13,289 of its 16,000 output tokens on iteration 4. Opus `max` peaked at
4,528. A harder prompt at `max` effort could reach the cap, which stops the run with
`stop_reason` `max_tokens`.

### Latency

Caching made no visible difference to latency at these prompt sizes. Sonnet `medium` averaged
1.2 s per request with or without the cache, and Opus `medium` went from 1.8 s (`none`) to 1.5 s
(`1h`). Output length drove the rest: Opus `max` requests averaged 15 to 18 seconds.

## The README's estimates, checked

- **Ranking.** Total cost ranked `1h` < `none` < `miss` in all 11 model and effort cells that ran
  all three modes, and `1h` < `none` held for Opus `max` as well. The `5m` position stays
  unmeasured.
- **`miss` pays about twice what `none` pays for the prompt.** Measured: 1.98x to 1.99x.
- **Default run cost.** The README assumed Opus 5.5, effort `low`, 10 iterations, "a few cents",
  and about $0.15 for `miss`. Nobody ran Opus at `low`, but the first 10 iterations of the Opus
  `medium` runs cost $0.126 (`none`), $0.065 (`1h`) and $0.211 (`miss`). The prompt side alone,
  which effort doesn't change, came to $0.094, $0.039 and $0.186. The README now uses these
  figures.
- **Iteration 1 size.** `architecture.md` estimated 350 tokens; the API counted 478–482.

## Projection: a lunch break mid-session

Projected on 2026-12-12 with `cache-demo-idle-projection`, before the measured runs below. No API
calls. The
projection re-prices the measured Opus 5.5 `xhigh` `1h` run with 12,000-character chunks
(`…_chunk12000_iter45_afe79b.json`) as a 50-turn session whose cache expires after turn 25. Turns
46 to 50 continue the run's average growth (4,413 tokens written and 503 output tokens per
turn). The compact variant assumes a 2,000-token summary and 3,000 thinking tokens for the
summary request.

| Variant | Requests | Prompt tokens | Before $ | Break $ | After $ | Total $ | vs no-break |
|---|---|---|---|---|---|---|---|
| no-break | 50 | 5,615,655 | 1.4153 | 0.0673 | 1.8636 | 3.3462 | 1.00x |
| keep | 50 | 5,615,655 | 1.4153 | 0.9281 | 1.8636 | 4.2070 | 1.26x |
| compact | 51 | 3,017,493 | 1.4153 | 0.1846 | 1.3435 | 2.9434 | 0.88x |

"Break" is turn 26, plus the summary request in compact.

- **What the lunch costs.** At turn 26 the prompt holds 114,559 tokens. Kept as it is, it gets
  written again at $8/M instead of read at $0.20/M: $0.93 for one request, against $0.07 with a
  live cache. The lunch adds $0.86, or 26%.
- **Compacting first.** The summary request costs $0.12: $0.02 to read the 110,359 cached tokens
  and $0.10 for its 5,000 output tokens. Turn 26 then sends 6,212 tokens instead of 114,559. Compact pays $0.18 at the break, and every later turn
  reads about 108,000 fewer tokens, which saves another $0.52 over turns 27 to 50. In total
  compacting saves $1.26 (30%) against keeping the history, and the session costs 12% less than
  it would have with no lunch at all.
- **The summary size barely matters.** Compacting stays cheaper than keeping while the summary is
  shorter than 40,522 tokens:

  | Summary + thinking tokens | Compact total | Saves vs keep | vs no-break |
  |---|---|---|---|
  | 500 + 1,000 | $2.85 | 32% | 0.85x |
  | 2,000 + 3,000 | $2.94 | 30% | 0.88x |
  | 5,000 + 3,000 | $3.04 | 28% | 0.91x |
  | 10,000 + 5,000 | $3.25 | 23% | 0.97x |
  | 20,000 + 5,000 | $3.57 | 15% | 1.07x |

- **A later break costs more.** The context grows every turn, so the expiry rewrites more:

  | Break after turn | Lunch adds (keep − no-break) | Compact saves vs keep | Break-even summary |
  |---|---|---|---|
  | 10 | $0.34 | 15% | 17,638 tokens |
  | 25 | $0.86 | 30% | 40,522 tokens |
  | 40 | $1.37 | 33% | 54,777 tokens |

- **Small contexts gain little.** On the 1,470-character run (about 15,000 tokens at turn 25) the
  lunch adds $0.11 (14%) and compacting saves only 6%. There the summary request and turn 26
  together cost $0.135, slightly more than keep's $0.129 miss. The whole saving comes from the
  shorter prefix afterwards.

Caveats: the system prompt here is under 100 tokens, while Claude Code's system prompt and tool
definitions survive compaction and get written again after any expiry. Claude Code turns write
more output, which compaction doesn't change. Both lower the percentage saved but not the dollars
the miss costs. A summary loses detail, and this measures cost only. A paid run would measure
the summary and thinking sizes. With a `5m` cache the miss would cost 1.25x input instead of 2x,
but no `5m` baseline exists yet.

## Measured: a lunch break mid-session

On 2026-12-12 `cache-demo-idle-break` ran the projection's scenario for real. Settings: Opus 5.5,
effort `xhigh`, 1-hour cache, bounded replies, 12,000-character chunks (the book four times over),
50 turns, the cache lost after turn 25. The three runs cost $10.62, plus $0.22 for a 4-turn smoke
test whose files stayed out of `data/`.

| Variant | Requests | Prompt tokens | Before $ | Break $ | After $ | Total $ | vs no-break |
|---|---|---|---|---|---|---|---|
| no-break | 50 | 5,617,763 | 1.4083 | 0.0631 | 1.8680 | 3.3395 | 1.00x |
| keep | 50 | 5,618,209 | 1.4104 | 0.9238 | 1.8644 | 4.1986 | 1.26x |
| compact | 51 | 3,099,289 | 1.4024 | 0.2734 | 1.4016 | 3.0773 | 0.92x |

"Break" is turn 26, plus the summary request in compact.

- **The lunch costs 26% without compaction.** Keep's turn 26 sent 114,584 tokens and had to
  write all of them again: $0.92, against $0.06 for no-break's turn 26 on a warm cache.
- **Compacting first saves 27%** ($1.12) against keeping the history, and the session ends 8%
  below no lunch at all. Compact's running cost drops below no-break's at turn 37.
- **The summary request** read the 110,365 cached tokens for $0.02 and cost $0.19 in all, almost
  all of it output: 8,212 tokens, of which 3,048 were thinking. It took 74 seconds. The summary ran
  to 2,364 words (5,164 tokens), well past the 1,500 words asked for. It noticed that the text
  loops and said where the third pass had reached.
- **After compacting**, turn 26 sent 9,428 tokens instead of 114,584, and turn 50 sent 115,658
  instead of 220,850. Turns 27 to 50 cost $1.40 against $1.86.
- **The runs held.** Every cache chain was unbroken except at the planned break, where keep and
  compact read 0 tokens. No-break kept one session id, and the other two switched once. All 151
  requests ended with `end_turn`; the largest reply, the summary, used 8,212 of 16,000 tokens.

### Projection against measurement

| Variant | Projected (2,000 + 3,000 assumed) | Projected with the measured sizes | Measured |
|---|---|---|---|
| no-break | $3.3462 | $3.3395 | $3.3395 |
| keep | $4.2070 | $4.2006 | $4.1986 |
| compact | $2.9434 | $3.0414 | $3.0773 |

The first column is the projection from the 45-turn afe79b run, with the assumed 2,000-token
summary and 3,000 thinking tokens. The second uses the new no-break run as its baseline with the
measured 5,164 summary and 3,048 thinking tokens. It lands within 0.05% of keep and 1.2% of
compact, and the prompt tokens agree to 0.04%. The rest is thinking noise: compact's turns
averaged 466 thinking tokens against 431 for no-break. With the assumed sizes the projection
overstated the saving (30% against the measured 27%), because the summary came out more than
twice as long as assumed. Even so, it stayed far below the 40,000-token break-even.

## Process notes

- The `ANTHROPIC_API_KEY` exported in the shell returned `401 invalid x-api-key`. Every run used a
  different, working key passed on the command line. The two runs that failed with the 401 sent
  nothing billable; we deleted their files. The file from a 3-iteration Haiku smoke test ($0.0004)
  disappeared from `data/`, and we never found what removed it.
- Subagents ran the batches, up to nine runs at once. No request hit a rate limit.
- Spend by batch: `max` $3.25, `xhigh` $2.33, `high` $1.95, `medium` $1.92, Haiku `low` $0.02.

## Open questions

- Run `5m` to measure its cost instead of computing it.
- Add gaps longer than 5 minutes between requests to show where `1h` beats `5m`.
- Repeat each cell a few times to size the run-to-run noise in thinking tokens.
- Fill the grid: Opus `max` `miss`, and `low` effort for all three models.
- Repeat the idle-break runs with a `5m` cache, at another break point, or with a Claude
  Code-sized system prompt that survives compaction.
