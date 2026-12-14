# Presentation: "Cache invalidation, priced"

A talk built from [`../README.md`](../README.md): what prompt caching saves on Claude, told
through the measured runs in `../data/`. It's for engineers who use Claude Code or the API.
There are 15 main slides and 7 backup slides, and each slide has speaker notes with the exact
figures and the README section they come from.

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

## Pictures from elsewhere

`assets/` holds the two README pictures that don't live in `../images/`, and the picture that
opens the Go present deck:

| File | Source |
|---|---|
| `2-hard-things.jpg` | Picture from karlton.org, downloaded on 2026-12-14 from `https://www.karlton.org/wp-content/uploads/2017/12/2-hard-things.jpg`. Only the Go present deck uses it |
| `kv-caching-nvidia.png` | Figure from NVIDIA's [Mastering LLM Techniques: Inference Optimization](https://developer.nvidia.com/blog/mastering-llm-techniques-inference-optimization/), downloaded on 2026-12-13 from `https://developer-blogs.nvidia.com/wp-content/uploads/2023/11/key-value-caching_.png` |
| `prompt-caching-prefix.svg` | Diagram from [How Claude Code uses prompt caching](https://code.claude.com/docs/en/prompt-caching), downloaded on 2026-12-13. This is the light version; the README embeds the dark one |
| `prompt-caching-prefix.png` | The SVG above, rasterised at 3× for the slides |

To rasterise the SVG again (from the repository root, with Google Chrome installed):

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless --hide-scrollbars \
  --user-data-dir="$(mktemp -d)" --force-device-scale-factor=3 --window-size=720,454 \
  --screenshot="$PWD/presentation/assets/prompt-caching-prefix.png" \
  "file://$PWD/presentation/assets/prompt-caching-prefix.svg"
```
