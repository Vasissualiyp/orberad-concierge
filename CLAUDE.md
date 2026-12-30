# actl-concierge

A plugin for agentctl-core (`plugin.toml`, `src/actl_concierge/`). It uses only the interfaces documented in the base's
`docs/interfaces.md`; it never edits the base.

- Checks: `scripts/check fast` before every commit, `scripts/check e2e [files]` for the browser.
- `scripts/sizes` runs in `scripts/check fast`.
- Python modules at most 400 lines, JavaScript modules at most 400 (600 fails), functions at most 80.
- `node.py` and what it imports use the standard library and the base only.
- Text of agents and names is data: redacted and capped on the server, text nodes only in the page.
- Examples use `alice`, `box1`, `demo-project`, `192.0.2.x` and `example.com`; no personal data anywhere.
- Tests never start a real model or a real agent.
- A setting that sends data, runs a program or names a provider is `x-file-only` (`conf.py`).
- A change to a service, a point or a page event is a change for other plugins: keep "For other plugins" in the
  README true.
- Real-server tests use `tests/realserver.py`, with `tests/fakeclaude.py` as the agent's program.
