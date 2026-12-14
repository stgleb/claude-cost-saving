# Presentation: "Cache invalidation, priced"

A talk built from [`../README.md`](../README.md): what prompt caching saves on Claude, told
through the measured runs in `../data/`. It's for engineers who use Claude Code or the API, and
it comes in two versions. The PowerPoint deck has 15 main slides and 7 backup slides, and each
slide has speaker notes with the exact figures and the README section they come from. The deck
for Go's present tool tells the same story in 13 slides (see
[Go present version](#go-present-version)).

## Build and check

Run these from the repository root. Both are free: they read files and call no API.

```bash
uv run presentation/build_deck.py    # writes presentation/cache-invalidation-priced.pptx
uv run presentation/check_deck.py    # checks the deck against README.md
```

`build_deck.py` takes the run count and total on the title slide, and the data for the two native
charts (slides 3 and 7), from `../data/*.json`. It stops if `data/` no longer matches the README
figures the slides quote. Every other figure is copied from the README, and each slide's footer
names the README section it comes from. Titles use Georgia and body text uses Arial. Both fonts
ship with macOS and Windows.

`check_deck.py` checks that:

- there are 10 to 15 main slides before the "Backup" divider;
- one main slide carries Phil Karlton's quote word for word;
- every picture the README embeds is on a main slide, and every chart it only links to is on a
  backup slide (files are compared by SHA-256);
- every slide has a title and speaker notes;
- no shape runs past the slide edge;
- no text is smaller than 10 pt.

It exits 0 when every check passes, 1 when one fails, and 2 when the deck is missing or can't be
read.

## Go present version

`cache-invalidation-priced.slide` is the talk for Go's
[present](https://pkg.go.dev/golang.org/x/tools/cmd/present) tool. Its 13 slides count the title
slide and the closing "Thank you" slide that present generates. It opens with Phil Karlton's
"two hard things" picture, then shows the seven pictures `../README.md` embeds, in README order,
with the context-window diagram from Claude's docs before the output slide. The slides carry
headlines, short text and three tables: what breaks the cache in Claude Code, model and cache
prices, and the prompt cost of a 20-turn run. The other figures are in the speaker notes, and
every figure comes from `../README.md`.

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

The file uses present's Markdown mode, which has no table syntax, so the tables on slides 5 and 6
are HTML, each styled by a `<style>` block scoped to its class. Speaker notes are lines that start with `: `, one paragraph per line. present inserts them
as HTML, so they can't contain `<`, `>` or `&`. The picture sizes fit present's 1100×700 slide in
Open Sans; if present can't load Open Sans from Google Fonts, the slides fall back to the
narrower Arial and still fit.

## Pictures from elsewhere

`assets/` holds the two README pictures that don't live in `../images/`, and two pictures only the
Go present deck uses: the one that opens it and the context-window diagram:

| File | Source |
|---|---|
| `2-hard-things.jpg` | Picture from karlton.org, downloaded on 2026-12-14 from `https://www.karlton.org/wp-content/uploads/2017/12/2-hard-things.jpg`. Only the Go present deck uses it |
| `kv-caching-nvidia.png` | Figure from NVIDIA's [Mastering LLM Techniques: Inference Optimization](https://developer.nvidia.com/blog/mastering-llm-techniques-inference-optimization/), downloaded on 2026-12-13 from `https://developer-blogs.nvidia.com/wp-content/uploads/2023/11/key-value-caching_.png` |
| `prompt-caching-prefix.svg` | Diagram from [How Claude Code uses prompt caching](https://code.claude.com/docs/en/prompt-caching), downloaded on 2026-12-13. This is the light version; the README embeds the dark one |
| `prompt-caching-prefix.png` | The SVG above, rasterised at 3× for the slides |
| `context-window.svg` | Diagram from Claude's docs, [Context windows](https://platform.claude.com/docs/en/build-with-claude/context-windows), downloaded on 2026-12-14 from `https://platform.claude.com/docs/images/context-window.svg`. The README links to that page but doesn't embed the diagram. Only the Go present deck uses it |

To rasterise the SVG again (from the repository root, with Google Chrome installed):

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless --hide-scrollbars \
  --user-data-dir="$(mktemp -d)" --force-device-scale-factor=3 --window-size=720,454 \
  --screenshot="$PWD/presentation/assets/prompt-caching-prefix.png" \
  "file://$PWD/presentation/assets/prompt-caching-prefix.svg"
```
