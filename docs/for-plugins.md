# orberad-concierge: for other plugins

Require what you use in your manifest and read it through the base.

**Browser service `concierge` 1.1** (`services.get('concierge', '>=1.1,<2')`):

- `ask(text, {via, spoken})`: the Send button. `via` is `'click'` or `'key'`. `spoken: true` asks for a short answer
  that can be read aloud; one from the records begins with who needs you, in full sentences.
- `insert(text, {focus})`, `set(text, {focus})`, `text()`, `submit(via)`: the message box; `set` replaces what is in it.
- `beforeSend(fn)`: run before a question is sent; a hook that throws or takes too long stops that send. Returns a
  remover.
- `segments(turnId)`: the answer of a turn as text pieces.
- `stop()`: the Stop button.
- `promoted()`: whether the conversation goes on as a real agent; nothing can be asked here then.
- `openPlans()`: a promise of the plans of this thread that wait for a person (proposed, not expired), oldest first, as
  the server has them: `[{id, title, agents}]`, `agents` counts the ticked rows. It only reads.
- `openConfirm()`: opens the confirm sheet of the newest plan whose button works, with its whole text; a person presses.
  Returns `{id, title, agents}` of what it opened, or `null` (no plan, or one that needs its tick on the card first). It
  is the only way to a plan.

`set`, `stop`, `promoted`, `openPlans` and the answer of `openConfirm` came with 1.1 (version 0.2.0 of this plugin).

**Points** (`points.contribute`, from a plugin that requires `concierge`):

- `concierge.composer_actions`: `{id, order?, mount(el, ctx) => {destroy()}}`; `ctx` has `sdk`, `phone`, `insert`,
  `set`, `text`, `submit(via, {spoken})` (a promise: `false` when nothing was sent), `beforeSend`.
- `concierge.turn_actions`: `{id, order?, applies(turn), mount(el, ctx) => {update(turn), destroy()}}`; `ctx` has
  `sdk`, `turn`, `thread`, `phone`. A control that is not wanted on every turn takes the class `cc-quiet` (any element
  inside `el`): it shows when the turn is hovered or holds the focus, and always where there is no hover (a touch
  screen). The class can be added and removed at any time.

**Page events:** `concierge.turn` `{turn, state, spoken}` when a question starts and ends; `concierge.segment`
`{turn, final, ...}` while the answer is written.

**Server service `concierge.threads` 1.1** (`services.get('concierge.threads', '>=1.1,<2')`):

- `turns(thread=None, upto=None, n=6)`: finished turns, oldest first: `id`, `seq`, `at`, `state`, `engine`, `q`,
  `spoken`, `error` (a stable code or `None`), `answer` (plain text, redacted), `tools` (`[{name, ok}]`, `ok` is `True`,
  `False` or `None`), `notes`.
- `promoted()`: whether the conversation goes on as a real agent, or that agent is just being started. Nothing can be
  asked then; a plugin that acts on the conversation should refuse too. It came with 1.1 (version 0.3.0 of this plugin),
  as did the class `cc-quiet`.
- `note(turn_id, owner, text)`: keep a note of your plugin on a turn. `notes(turn_id)` reads them.

**Server point `concierge.engines`:** an object with `id`, `label`, `available(conf) -> str | None` (why it cannot be
used) and `run(spec, sink, stop) -> EngineResult`. See `orberad_concierge/engines/__init__.py` for `EngineSpec`
(system text, prompt, model, how to start the read tools, a private directory, a clean environment, limits), `Sink`
(`delta(text)`, `tool(call_id, name, state, ok)`) and `EngineResult`.

A spawn plan shows "Open in Quick chat" when a browser service `quickchat` 1.x offers `open({text})`.

## Tools for agents

With `tools_for_agents = true`, the base's MCP server offers three tools that only read: `concierge_when` (a time
phrase to explicit bounds), `concierge_activity` (what happened in a window) and `concierge_find` (who is working on
something). They are off by default.
