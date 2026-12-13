# Presentation: "Cache invalidation, priced"

A talk built from [`../README.md`](../README.md): what prompt caching saves on Claude, told
through the measured runs in `../data/`.

## Pictures from elsewhere

`assets/` holds the two README pictures that don't live in `../images/`:

| File | Source |
|---|---|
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
