@AGENTS.md

## Claude Code notes

- Before a paid run, tell the user the settings and the expected cost and wait for their go-ahead.
  `uv run pytest`, `uv run cache-demo --help`, `uv run cache-demo-reply-limit --help`,
  `uv run cache-demo-report`, `uv run .claude/skills/plotting-experiment-costs/scripts/plot_costs.py`,
  `uv run cache-demo-idle-projection`,
  `uv run cache-demo-idle-break --help` and `uv run cache-demo-idle-break --compare` are free to
  run.
- Don't open `.env` with Read, `cat` or `grep`: it holds the user's API key. Check that it exists
  with `test -f .env`.
- Before changing request, caching or pricing code, load the `claude-api` skill and check SDK
  parameters and prices against it rather than memory.
