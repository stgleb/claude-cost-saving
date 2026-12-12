# Prompt caching: the docs, checked against our runs

This document reads Claude's documentation on prompt caching, thinking, effort and pricing
(fetched on 2026-12-12) and checks each claim against the 51 runs in `data/`. Three labels mark
where a statement comes from:

- **Docs**: the documentation says it. A link points to the page.
- **Measured**: a run in `data/` recorded it. `findings.md` has the full results.
- **Computed**: we derived it from recorded token counts, with no API call.

`architecture.md` explains how `cache-demo` builds its requests. Every figure from `data/` here
comes from a read-only pass over the JSON files.

## Summary

| Question | Short answer |
|---|---|
| Why is a cache needed? | The API keeps no state between requests. Each turn sends the whole conversation again, and the model processes every token of it again. A 50-turn session sent 25 times its final context. With a cache, each token pays one write and then 0.05x of the input price on every later turn (Opus and Sonnet 5.5). |
| What is cached? | The model's processed state (the KV cache) for the prompt prefix up to a marked block, held in memory and keyed by a hash of the exact prefix. It holds no raw text, and a reply enters it only when the next request sends that reply back. |
| How is a session laid out? | `tools`, then `system`, then `messages`. The cached prefix is everything up to and including the block that carries `cache_control`. |
| How does each turn add to it? | Request *n* repeats request *n−1* byte for byte and appends the previous reply and the new user message. It reads the old part from the cache and writes the new part. |
| How does effort change session length? | Effort sets how many output tokens a reply spends, thinking included. Thinking joins the session only if you send it back. `cache-demo` sends back reply text alone, so its sessions grow by about 410 tokens per turn at every effort. Replayed thinking would make an Opus `max` session grow 5.4 times faster. |
| What does it cost? | A write costs 1.25x the input price (5 minutes) or 2x (1 hour). A read costs 0.1x, 0.05x on Opus and Sonnet 5.5, and 0.025x on Fable and Mythos 5.1 and 5.2. A 5-minute write pays off after one read, a 1-hour write after two. |

## Why the cache is needed

### Every request carries the whole conversation

**Docs.** Each turn's input "contains all previous conversation history plus the current user
message", and the reply "becomes part of the input for the next turn"
([Context windows](https://platform.claude.com/docs/en/build-with-claude/context-windows)).
The model reads all of it on every request. The message-threads beta lets you send only the new
messages, but "a thread does not cache your prompt for you" and "threads do not change pricing or
rate limits" ([Message threads](https://platform.claude.com/docs/en/build-with-claude/message-threads)).

If each turn adds *g* tokens, request *n* holds about *n·g* tokens, and *n* turns send about
*g·n²/2* in total. Input cost grows with the square of the session length.

**Measured.** Total prompt tokens sent, divided by the size of the last prompt:

| Runs | Turns | Prompt tokens sent | Last prompt | Ratio |
|---|---|---|---|---|
| The 36-run grid, chunk 1,024 | 20 | 86,987–88,933 | 8,212–8,414 | 10.6x |
| Opus `xhigh` `1h`, chunk 1,470 | 50 | 737,312 | 29,060 | 25.4x |
| Idle-break no-break, chunk 12,000 | 50 | 5,617,763 | 220,798 | 25.4x |

Without a cache, each of those tokens pays the full input price.

### What the cache changes

With a cache, a token pays one write when it first appears and one read on every later turn. On
Opus 5.5 with the 1-hour TTL, a token added at turn 25 of 50 is read back 25 times:

- no cache: 26 × $4 = $104 per million such tokens
- 1-hour cache: $8 + 25 × $0.20 = $13 per million

**Measured** ([findings](findings.md#the-prompt-bill-depends-on-model-and-cache-mode-alone)): over
20 turns the 1-hour cache cut the prompt bill by 76% on Opus and Sonnet 5.5 and by 71% on Haiku
5.5, whose reads cost 0.1x instead of 0.05x. The `miss` mode writes the whole prompt on every
request and reads nothing back; it paid 1.98x to 1.99x the uncached prompt bill.

The idle-break runs show one turn in isolation. At turn 26 the conversation held about 114,600
tokens:

| Run | Read | Written | Prompt cost of turn 26 |
|---|---|---|---|
| no-break (warm cache) | 110,389 | 4,192 | $0.056 |
| keep (cache lost at the break) | 0 | 114,580 | $0.917 |

### Latency and rate limits

**Docs.** A cache hit reduces "processing time and costs", and "you generally see improved
time-to-first-token for long documents". Cache hits "are not deducted against your rate limit"
([Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)).

**Measured.** `cache-demo` times whole non-streaming requests, not the first token. At turn 26
above, no-break took 4.2 s and keep, with its 114,580-token miss, took 3.7 s. Both wrote similar
replies (376 and 357 output tokens), and the miss didn't make keep slower. Whole-request times
can't isolate the first token, so our data neither confirms nor refutes that claim.

## What is actually cached

### The model's processed prefix

**Docs.** "KV (key-value) cache representations and cryptographic hashes of cached content are
held in memory only and are not stored at rest." Anthropic stores neither your prompt text nor
Claude's replies. An entry lives at least 5 minutes or 1 hour and is then deleted "promptly,
though not immediately" ([Data retention](https://platform.claude.com/docs/en/build-with-claude/prompt-caching#data-retention)).

The docs stop there. The usual explanation for the prefix rule: before answering, the model
computes keys and values for every prompt token at every layer, and each token's values depend
on every token before it. A stored state therefore fits only the exact prefix that produced it.
Change one early byte and every state after it goes stale.

### What one cache entry covers

**Docs** ([Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)):

- **The prefix, in render order.** Caching "covers the full prefix: `tools`, `system`, and
  `messages` (in that order), up to and including the block designated with `cache_control`."
- **An exact match.** The key is a cumulative hash of the prefix ending at the breakpoint. Hits
  "require 100 percent identical prompt segments, including all text and images."
- **Writes at breakpoints only.** A marked block writes one entry. The API writes no entries at
  earlier positions.
- **Reads look back.** On each request the API checks the hash at the breakpoint, then walks back
  one block at a time, at most 20 blocks, looking for an entry an earlier request wrote. "It is
  looking for prior writes, not for stable content."
- **The request, never the response.** The docs' tool-use example notes that "Request 2 caches
  its request content (not the response)". A reply enters the cache on the next turn, when you
  send it back as history and that request writes it.
- **Ready once the response starts.** "A cache entry only becomes available after the first
  response starts." Requests sent in parallel before then can't read it.
- **No effect on the answer.** "The response you receive is identical to what you would get if
  prompt caching were not used."
- **A lifetime that resets on reads.** Five minutes by default, or one hour with `ttl: "1h"`.
  Each read refreshes the entry for free. The clock starts when the request starts, so a
  4-minute generation leaves about 1 minute of a 5-minute entry.
- **One organization, one workspace.** Organizations never share caches. On the Claude API,
  Claude Platform on AWS and Microsoft Foundry, each workspace builds its own.

The `claude-api` skill adds that caches are model-scoped: switching models starts cold.

### What you can't cache

**Docs.**

- Thinking blocks can't carry `cache_control`. They do get cached inside earlier assistant turns,
  and "they DO count as input tokens when read from cache."
- Sub-content blocks such as citations; cache the document block instead. Empty text blocks.
- Prompts shorter than the model's minimum. The API caches nothing and returns no error; both
  cache fields read 0.

**Measured.** Iteration 1 of every 1,024-character run sent 478–482 tokens, under the 512-token
minimum, and both cache fields came back 0. The runner flags it with `no cache activity`.

### What breaks a cache entry

**Docs.** The cache follows `tools` → `system` → `messages`, and a change at one level
invalidates that level and every level after it:

| What changes | Tools cache | System cache | Messages cache |
|---|---|---|---|
| Tool definitions | ✘ | ✘ | ✘ |
| Web search or citations toggle | ✓ | ✘ | ✘ |
| `speed` (fast mode on or off) | ✓ | ✘ | ✘ |
| `tool_choice` | ✓ | ✓ | ✘ |
| Adding or removing images | ✓ | ✓ | ✘ |
| Thinking configuration | model-specific | model-specific | ✘ |
| Top-level `effort` | model-specific | model-specific | ✘ |
| A thinking block the API drops | ✓ | ✓ | ✘ |

Any edit to a cached message changes the prefix from that message on. Claude Opus 5.5, Sonnet
5.5 and Haiku 5.5, among others, offer two ways around an edit: append a `{"role": "system"}`
message instead of editing `system`, and change effort with a per-message effort system message
(beta) instead of the top-level value. Both leave the cached prefix intact.

`cache-demo`'s `miss` mode uses the first rule on purpose: it changes the session id on the first
line of the system prompt every turn, so no request can read what the previous one wrote.

## Session layout

**Docs.** A request renders `tools`, then `system`, then `messages`. Everything counts toward the
context window: the system prompt, every message (tool results, images and documents included),
the tool definitions, and the output of the current turn, thinking included. Claude Opus,
Sonnet and Haiku 5.5 have a 1M-token window and can write up to 128K output tokens per request
([Context windows](https://platform.claude.com/docs/en/build-with-claude/context-windows)).

Request *n* of a `cache-demo` run with `CACHE_TTL=1h`:

```
tools       (none)
system      "3f9a1c2e"                       session id, fixed for the run
            "The line above is a session identifier; ignore it."
            "You are reading ... one passage at a time. Reply ..."   (under 100 tokens)
messages    user       passage 1
            assistant  reply 1       text only, thinking dropped
            user       passage 2
            ...
            assistant  reply n-1
            user       passage n     <- cache_control {type: "ephemeral", ttl: "1h"}
```

The usage fields split that prompt into three regions. The docs define `input_tokens` as the
tokens after the last breakpoint, and the total prompt as the sum of all three
([Tracking cache performance](https://platform.claude.com/docs/en/build-with-claude/prompt-caching#tracking-cache-performance)):

| Field | Region | Opus `xhigh` `1h`, iteration 3 |
|---|---|---|
| `cache_read_input_tokens` | the prefix an earlier request wrote | 885 |
| `cache_creation_input_tokens` | from there to the breakpoint | 422 |
| `input_tokens` | after the breakpoint | 4 |
| `output_tokens` | the reply, thinking included | 306 (248 thinking) |

**Measured.** Every cached request in `data/` reported 4 uncached tokens. We mark the last block
we send, so those 4 tokens come from whatever the API renders after it. The largest prompt in
`data/`, 220,850 tokens, filled 22% of the 1M window.

## How each turn adds to a session

**Docs.** The automatic-caching table shows the pattern: request 2 reads the system prompt
through user message 2 from the cache and writes assistant reply 2 plus user message 3, and so
on ([Automatic caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching#how-automatic-caching-works-in-multi-turn-conversations)).

**Measured.** The first four iterations of the Opus `xhigh` `1h` run with 1,024-character chunks:

| Iteration | Uncached | Written | Read | Output (thinking) | What happened |
|---|---|---|---|---|---|
| 1 | 480 | 0 | 0 | 337 (282) | under 512 tokens: nothing cached |
| 2 | 4 | 885 | 0 | 309 (251) | first write: everything through passage 2 |
| 3 | 4 | 422 | 885 | 306 (248) | reads iteration 2's entry, writes reply 2 and passage 3 |
| 4 | 4 | 420 | 1,307 | 278 (221) | reads 885 + 422 |

Two rules hold in every cached run in `data/`:

- reads at request *n* = reads + writes at request *n−1*. Every request follows it, apart from
  the planned break in the keep and compact idle-break runs.
- writes at request *n* = reply *n−1* (text) + passage *n*, from the second cached request on.

You pay for the thinking (248 tokens at iteration 3) once, as output. It never enters the
session, because `cache-demo` doesn't send it back.

How much a turn adds depends on the chunk size: 408–418 tokens at 1,024 characters (about 355
for the passage and its message, about 55 for the reply), 560–580 at 1,470 and 4,413 at 12,000.

### Timing

**Docs.** A prompt you send more often than every 5 minutes belongs in the 5-minute cache,
"because it keeps refreshing at no additional charge". The 1-hour cache suits prompts used less
often than every 5 minutes but more often than every hour
([1-hour cache duration](https://platform.claude.com/docs/en/build-with-claude/prompt-caching#1-hour-cache-duration)).
The `claude-api` skill adds the last case: past an hour neither TTL keeps the entry, so re-warm
on a schedule or accept the miss.

**Measured.** No request in the grid took longer than 50 seconds. The longest in `data/`, an
Opus `max` request with unbounded replies, took 156 seconds. Each request started less than 3
minutes after the one before it, so a 5-minute TTL would have kept every hit at 1.25x instead of
2x per written token. Computed from the recorded writes, that saves $0.025 per 20-turn Opus run
([findings](findings.md#5m-would-have-matched-1h-here-for-less)).

### Limits

**Docs.** At most 4 breakpoints per request, and each looks back at most 20 blocks. A
conversation that adds 20 or more blocks between writes loses its read unless an earlier
breakpoint covers the gap. `cache-demo` adds two or three blocks per turn and uses one
breakpoint.

## How effort affects session length

### What the docs say

- Effort "affects all tokens in the response": text, tool calls and thinking. Claude Opus 5.5
  and Haiku 5.5 default to `medium`, other models to `high`. Effort is "a behavioral signal, not
  a strict token budget"; `max_tokens` is the hard limit
  ([Effort](https://platform.claude.com/docs/en/build-with-claude/effort)).
- You pay for thinking as output once, when Claude generates it. On "keep-all" models
  (Opus 4.5 and later, Sonnet 4.6 and later, Haiku 5.5, Fable, Mythos), earlier thinking blocks
  that you send back stay in context, count toward the window and cost input tokens on every
  later request, cached like the rest of the history. Older models strip them
  ([Thinking](https://platform.claude.com/docs/en/build-with-claude/thinking#thinking-and-the-context-window)).
- The docs ask you to send thinking back: required within a tool-use turn, recommended across
  turns. Leaving out earlier turns' thinking is allowed outside tool use.
- The thinking configuration and effort level render into the prompt. A new top-level effort
  mid-session invalidates at least the messages cache, so "pick an effort level at the start and
  keep it constant" unless the model supports per-message effort.

### Measured: effort leaves `cache-demo` sessions the same length

`cache-demo` re-sends reply text only (`cache_modes.HISTORY_POLICY`). The twelve
1,024-character `1h` runs, 20 turns each:

| Model | Effort | Output/request | Thinking/request | Reply text/request | Growth/turn | Output share of bill |
|---|---|---|---|---|---|---|
| Opus 5.5 | medium | 109 | 56 | 53 | 410 | 34% |
| Opus 5.5 | high | 94 | 39 | 54 | 411 | 31% |
| Opus 5.5 | xhigh | 407 | 354 | 54 | 411 | 66% |
| Opus 5.5 | max | 1,841 | 1,787 | 55 | 412 | 90% |
| Sonnet 5.5 | medium | 61 | 0 | 61 | 418 | 22% |
| Sonnet 5.5 | high | 55 | 0 | 55 | 412 | 21% |
| Sonnet 5.5 | xhigh | 268 | 214 | 54 | 411 | 56% |
| Sonnet 5.5 | max | 905 | 854 | 51 | 408 | 81% |
| Haiku 5.5 | medium | 55 | 0 | 55 | 413 | 18% |
| Haiku 5.5 | high | 81 | 28 | 53 | 410 | 24% |
| Haiku 5.5 | xhigh | 102 | 51 | 51 | 409 | 29% |
| Haiku 5.5 | max | 3,392 | 3,340 | 51 | 409 | 93% |

Thinking per request ranged from 0 to 3,340 tokens, and the session grew by 408–418 tokens per
turn at every setting. The system prompt caps the visible reply at 25 words, so effort changed
the bill through output alone.

Reply length does grow the session. The reply-limit pairs (Opus 5.5, `1h`, chunk 1,470, 10
turns) dropped that cap:

| Effort | Reply limit | Reply text/request | Growth/turn |
|---|---|---|---|
| medium | bounded | 55 | 562 |
| medium | unbounded | 385 | 887 |
| max | bounded | 54 | 562 |
| max | unbounded | 519 | 1,005 |

### Computed: sessions with thinking sent back

An application that follows the docs and sends thinking back on a keep-all model adds each
turn's thinking to the history. This projection reuses each run's measured thinking and lets it
join the history: written once at the 1-hour price, then read on every later turn. Real thinking
would vary. The docs don't say whether a block returned with `display: "omitted"` (the default
on these models) costs its full thinking count when replayed, and no run measured it.

| Model | Effort | Growth/turn, measured | With thinking | Factor | Turn-20 prompt, measured | With thinking | Extra cost | vs run total |
|---|---|---|---|---|---|---|---|---|
| Opus 5.5 | medium | 410 | 469 | 1.1x | 8,275 | 9,399 | $0.0114 | +9% |
| Opus 5.5 | high | 411 | 453 | 1.1x | 8,292 | 9,081 | $0.0081 | +7% |
| Opus 5.5 | xhigh | 411 | 766 | 1.9x | 8,286 | 15,036 | $0.0656 | +27% |
| Opus 5.5 | max | 412 | 2,207 | 5.4x | 8,302 | 42,411 | $0.3363 | +41% |
| Sonnet 5.5 | xhigh | 411 | 630 | 1.5x | 8,294 | 12,450 | $0.0201 | +21% |
| Sonnet 5.5 | max | 408 | 1,286 | 3.2x | 8,231 | 24,911 | $0.0821 | +37% |
| Haiku 5.5 | high | 410 | 440 | 1.1x | 8,274 | 8,832 | $0.0002 | +6% |
| Haiku 5.5 | xhigh | 409 | 462 | 1.1x | 8,246 | 9,266 | $0.0004 | +11% |
| Haiku 5.5 | max | 409 | 3,875 | 9.5x | 8,244 | 74,110 | $0.0199 | +55% |

Sonnet `medium` and `high` and Haiku `medium` wrote no thinking, so nothing changes for them. The
45-turn Opus `xhigh` run with 12,000-character chunks would grow by 4,858 tokens per turn instead
of 4,413 (1.1x), reach 217,975 tokens instead of 198,389, and cost $0.25 (9%) more.

With thinking in the history, effort sets session length too. At `max`, a session whose turns
add little input grows 3 to 10 times faster. When each turn adds thousands of input tokens, as
in a coding agent that reads files, thinking adds about a tenth.

### Effort decides how much of the bill caching can reach

Caching discounts the prompt and leaves output alone. **Measured**
([findings](findings.md#thinking-tokens-decide-how-much-of-the-total-caching-can-touch)), the
`1h` run's total as a share of the `none` run's:

| Effort | `1h` vs `none` |
|---|---|
| medium, high | 0.28x–0.35x |
| xhigh | 0.36x–0.50x |
| max | 0.66x–0.89x |

## Model pricing

**Docs** ([Pricing](https://platform.claude.com/docs/en/about-claude/pricing), 2026-12-12), USD
per million tokens, with each model's minimum cacheable prompt
([Cache limitations](https://platform.claude.com/docs/en/build-with-claude/prompt-caching#cache-limitations)):

| Model | Input | 5m write | 1h write | Cache read | Read multiplier | Output | Minimum cacheable |
|---|---|---|---|---|---|---|---|
| Fable 5.2, Mythos 5.2 | 8 | 10 | 16 | 0.20 | 0.025x | 40 | 512 |
| Fable 5.1, Mythos 5.1 | 10 | 12.50 | 20 | 0.25 | 0.025x | 50 | 512 |
| Fable 5, Mythos 5 | 10 | 12.50 | 20 | 1.00 | 0.1x | 50 | 512 |
| Opus 5.5 | 4 | 5 | 8 | 0.20 | 0.05x | 20 | 512 |
| Opus 5 | 5 | 6.25 | 10 | 0.50 | 0.1x | 25 | 512 |
| Opus 4.8 | 5 | 6.25 | 10 | 0.50 | 0.1x | 25 | 1,024 |
| Opus 4.7 | 5 | 6.25 | 10 | 0.50 | 0.1x | 25 | 2,048 |
| Opus 4.6 | 5 | 6.25 | 10 | 0.50 | 0.1x | 25 | 4,096 |
| Sonnet 5.5 | 2 | 2.50 | 4 | 0.10 | 0.05x | 10 | 512 |
| Sonnet 5 | 2 | 2.50 | 4 | 0.20 | 0.1x | 10 | 1,024 |
| Sonnet 4.6 | 3 | 3.75 | 6 | 0.30 | 0.1x | 15 | 1,024 |
| Haiku 5.5, prompt up to 100K | 0.10 | 0.125 | 0.20 | 0.01 | 0.1x | 0.50 | 512 |
| Haiku 5.5, prompt over 100K | 0.50 | 0.625 | 1.00 | 0.05 | 0.1x | 2.50 | 512 |
| Haiku 4.5 | 1 | 1.25 | 2 | 0.10 | 0.1x | 5 | 4,096 |

`src/cache_demo/pricing.py` matches every row it carries. It leaves out Haiku 4.5, which needs
`budget_tokens` instead of adaptive thinking.

### Break-even

A token read back *k* times costs (1 + *k*) × input without a cache. With a cache it costs the
write plus *k* reads. Using the 0.1x read price, the worst case:

- 5-minute write: 1.25 + 0.1*k* < 1 + *k* from *k* = 1. One read pays for it.
- 1-hour write: 2 + 0.1*k* < 1 + *k* from *k* = 2. Two reads pay for it.

The docs give the same thresholds. Cheaper reads widen the margin after break-even but don't
move these thresholds.

### What stacks on top

**Docs** ([Pricing](https://platform.claude.com/docs/en/about-claude/pricing)):

- **Batch API**: half price on input and output, combined with the cache multipliers. Batch
  requests run in any order, so cache hits there are best effort.
- **US-only inference** (`inference_geo`): 1.1x on every category, cache reads and writes
  included, on Claude 4.6 and later.
- **Fast mode**: Opus 5.5 at $8 input and $40 output, with the cache multipliers applied on
  top. Switching `speed` invalidates the system and messages caches.
- **Long context**: the 1M window costs the standard price per token on every 4.6-or-later model
  except Haiku 5.5. A Haiku 5.5 request whose prompt passes 100,000 tokens, cache reads and
  writes included, pays the higher row for the whole request.
- **Tokenizer**: Claude 4.7 and later models count about 30% more tokens for the same text.

## What this means in practice

- Keep every request a byte-for-byte prefix of the next one. In a growing conversation, mark the
  newest block. When the end of the prompt varies per request, mark the end of the shared part.
- Hold model, thinking settings and effort fixed for a session. Change instructions with a
  `role: "system"` message and effort with a per-message effort message where the model supports
  them.
- Pick the TTL from the gap between requests. Back-to-back turns need only 5 minutes.
- Before a break longer than the TTL, compact while the cache is warm. Measured: 27% cheaper
  than keeping the history ([findings](findings.md#measured-a-lunch-break-mid-session)).
- On Fable and Mythos 5.1 and 5.2, where reads cost 0.025x, the `claude-api` skill recommends a
  keep-alive (re-send the last request with `max_tokens: 0`) over the 1-hour TTL.
- Check `cache_read_input_tokens` after every change to how you build the prompt. A broken prefix
  raises no error; the bill grows. Cache diagnostics, where available, names where two
  requests diverged.

## What our runs don't test

- The 5-minute TTL, and gaps between requests longer than 5 minutes.
- Time to first token.
- Tools, images, documents and more than one breakpoint.
- Thinking sent back in the history; the table above is a projection.
- Server-side compaction, message threads and the keep-alive request.
