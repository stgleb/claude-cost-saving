# Presentation: "Cache invalidation, priced"

A talk built from [`../README.md`](../README.md): what prompt caching saves on Claude, told
through the measured runs in `../data/`. It's for engineers who use Claude Code or the API.

`cache-invalidation-priced.slide` is the talk for Go's
[present](https://pkg.go.dev/golang.org/x/tools/cmd/present) tool. Its 13 slides count the title
slide and the closing "Thank you" slide that present generates. It opens with Phil Karlton's
"two hard things" picture, then shows the seven pictures `../README.md` embeds, in README order,
with the context-window diagram from Claude's docs before the output slide. The slides carry
headlines, short text and three tables: what breaks the cache in Claude Code, model and cache
prices, and the prompt cost of a 20-turn run. The other figures are in the speaker notes, and
every figure comes from `../README.md`.

## Run

Run it from the repository root. It's free: it serves files and calls no API.

```bash
go -C presentation tool present -notes -play=false
```

Then open <http://127.0.0.1:3999/cache-invalidation-priced.slide>. The arrow keys move between
slides, and N opens the speaker notes in a second window, so allow pop-ups for the page.
`-play=false` turns off present's local code runner, which the deck doesn't use. The first run
downloads and builds present: `go.mod` pins golang.org/x/tools v0.49.0, the newest release that
builds with Go 1.25.

present serves every file under the directory it runs in. `go -C presentation` runs it in
`presentation/`; run in the repository root, it would also serve `.env` and your API key.
`images` is a symlink to `../images`, which lets the slide show the README's charts without
copies; a checkout without symlinks shows the five charts as broken images. Keep present on its
default address, 127.0.0.1. It accepts `%2e%2e` in a URL, so a crafted request can make it list
folders anywhere on disk, render any `.slide` or `.article` file and show whether a file exists.
Browsers rewrite `%2e%2e` before they send a request, so a web page can't do this, but a program
on your machine can. Every other file still comes only from `presentation/` and the charts in
`images`, so `.env` stays out of reach.

## Editing

The file uses present's Markdown mode, which has no table syntax, so the tables on slides 5 and 6
are HTML, each styled by a `<style>` block scoped to its class. Speaker notes are lines that start with `: `, one paragraph per line. present inserts them
as HTML, so they can't contain `<`, `>` or `&`. The picture sizes fit present's 1100×700 slide in
Open Sans; if present can't load Open Sans from Google Fonts, the slides fall back to the
narrower Arial and still fit.

## Pictures from elsewhere

`assets/` holds the four pictures the deck shows that don't live in `../images/`:

| File | Source |
|---|---|
| `2-hard-things.jpg` | Picture from karlton.org, downloaded on 2026-12-14 from `https://www.karlton.org/wp-content/uploads/2017/12/2-hard-things.jpg` |
| `kv-caching-nvidia.png` | Figure from NVIDIA's [Mastering LLM Techniques: Inference Optimization](https://developer.nvidia.com/blog/mastering-llm-techniques-inference-optimization/), downloaded on 2026-12-13 from `https://developer-blogs.nvidia.com/wp-content/uploads/2023/11/key-value-caching_.png` |
| `prompt-caching-prefix.svg` | Diagram from [How Claude Code uses prompt caching](https://code.claude.com/docs/en/prompt-caching), downloaded on 2026-12-13. This is the light version; the README embeds the dark one |
| `context-window.svg` | Diagram from Claude's docs, [Context windows](https://platform.claude.com/docs/en/build-with-claude/context-windows), downloaded on 2026-12-14 from `https://platform.claude.com/docs/images/context-window.svg`. The README links to that page but doesn't embed the diagram |
