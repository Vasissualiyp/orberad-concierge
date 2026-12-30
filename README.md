# orberad-concierge

<img src="docs/orberad.svg" align="right" width="72" alt="The logo of Orberad">

A plugin for [Orberad](https://github.com/Vasissualiyp/orberad): one chat about your whole fleet of agents.
Ask who needs you or what happened; the answer links to the agents, and anything you ask it to do waits for your confirm.

![The concierge answering "who needs me right now?", the named agents ringed in the graph](docs/screenshots/answer.png)

## What it does

- A dock beside every page (key `c`), a page on a phone, and a workspace panel.
- Answers carry chips that lead to the agents and highlight them in the list and the graph.
- With a model: streamed answers, **Stop**, **Retry**, follow-up questions, earlier conversations.
- **Plan cards**: send a message, mark, move between groups, hand off, start, stop or remove agents. One row per
  agent; untick what you do not want, edit the text, confirm once.
- Right click or long press on a chip: shell commands to copy.
- Drag an agent or a group onto the chat to ask about it.
- Continue the conversation as a real agent, and come back.
- The same from a terminal, with `orberad concierge`.

<p>
  <img src="docs/screenshots/plan.png" width="68%" alt="The plan card for &quot;ask the finished agents what is left to do&quot;: message, two agents, Send button">
  <img src="docs/screenshots/phone.png" width="24%" alt="The same answer on a phone">
</p>

The pictures show made-up data and a scripted stand-in for the model.

## What you need

- Orberad 1.13 or newer (below 2).
- Optional, for answers by a model: the `claude` or the `opencode` command line program, signed in.
- Optional plugin: [quickchat](https://github.com/Vasissualiyp/orberad-quickchat). A plan that starts an agent then offers
  "Open in Quick chat".

Without model use the answers come from the fleet's own records, and nothing leaves the machine. Plans need a model.

## Install

1. Install [Orberad](https://github.com/Vasissualiyp/orberad).
2. Add the plugin:

   ```sh
   orberad plugin add https://github.com/Vasissualiyp/orberad-concierge
   ```

3. Model use is off until you turn it on. To use a model, put this into `~/.config/orberad/config.toml`:

   ```toml
   [plugins.concierge]
   models_on = true
   ```

4. Restart the web server with `orberad web restart` (or start it with `orberad web serve`).
5. `orberad plugin ls` shows `concierge` as `ok`. In the web page, press `c`: the chat opens. Ask "who needs me right
   now?".

**From a checkout** instead of `orberad plugin add`, name the directory in `config.toml`, then restart:

```toml
[plugins]
paths = ["/home/alice/src/orberad-concierge"]
```

**Update, switch off, remove:**

```sh
orberad plugin update concierge
orberad plugin disable concierge       # and: orberad plugin enable concierge
orberad plugin remove concierge        # keeps its settings and state; --purge deletes them
orberad web restart                # after any of these
```

A directory named in `paths` cannot be removed with `remove`: take it out of the file. See
[Plugins](https://github.com/Vasissualiyp/orberad/blob/main/docs/plugins.md).

## A first question

1. Press `c`, or open the Concierge dock. On a phone it is a page under **More**.
2. Ask `who needs me right now?`. The answer names the agents that wait for you; press a chip to open one.
3. **Frame** shows the highlighted agents in the graph, **Clear** removes the highlight.
4. With a model, ask for an action, for example "ask the finished agents what is left to do". Read the plan card and
   press its button. Nothing runs before that.
   A message row says "done" once the text is typed and entered in the agent's terminal. That does not mean that the
   agent has read it: open the agent to see.

In a terminal:

```sh
orberad concierge ask "who needs me?"       # --engine claude, opencode or offline
orberad concierge thread             # the current conversation; --limit N turns
orberad concierge topic --yes        # start a new one
orberad concierge forget --yes       # delete the earlier conversations
orberad concierge plan show ID
orberad concierge plan confirm ID
```

These are for a person: run inside an agent, the command is refused.

## Settings

All under `[plugins.concierge]`. **config.toml only** means the web can show it at most; a value sent by the web is
refused or has no effect. These are the settings that send data, run a program or name a provider.

| setting | default | class | meaning |
|---|---|---|---|
| `models_on` | `false` | config.toml only | send questions to a model |
| `opencode_model` | empty | config.toml only | the model opencode uses (`provider/model`); opencode is not used without it |
| `claude_command` | `claude` | config.toml only | the program and its first arguments |
| `opencode_command` | `opencode` | config.toml only | the program and its first arguments |
| `env` | none | config.toml only, never shown | extra environment of the engines (keys, a proxy) |
| `engine_order` | `["claude", "opencode"]` | web | which engine is tried first and next |
| `claude_model` | the program's own | web | |
| `tools_for_agents` | `false` | web | offer the three read tools to agents (restart) |
| `timezone` | the system's | web | the zone of "since 1pm" |
| `promote_kind` | `claude` | web | the kind of the real agent |
| `promote_model` | the program's own | web | its model |
| `turn_timeout_s` | 180 | web (the base's settings page) | seconds for one question |
| `max_tool_calls` | 24 | web (the base's settings page) | reads of the model in one question |
| `budget_usd_turn` | 0.5 | web (the base's settings page) | money for one question (claude) |
| `turns_per_day` | 200 | web (the base's settings page) | questions a day |
| `usd_per_day` | 5 | web (the base's settings page) | money a day, as the engines report it |
| `plan_steps_per_day` | 300 | web (the base's settings page) | agents acted on by plans a day |
| `plan_starts_per_day` | 30 | web (the base's settings page) | agents started by plans a day |
| `archive_days` | 30 | web (the base's settings page) | how long earlier conversations are kept |
| `archive_max` | 20 | web (the base's settings page) | how many are kept |

The sheet inside the concierge edits the rows marked plain "web"; it shows model use and the opencode model read only.
`[models] deny` of the base is honoured for every engine, and for the model of a plan and of a promoted agent.

## Privacy and security

**What a model gets to see.** With model use on, each question sends to the chosen engine: your question, the last few
questions and answers of this thread, the time and zone, a short digest of the fleet (agent names, states, titles,
places, group names), and what the model reads through the concierge's read tools (agent titles, recent prompts and
replies, group descriptions, activity). Secrets that look like keys or passwords are replaced before sending; this is
pattern matching and cannot find every secret. Nothing is sent while model use is off.

The model can read, link, highlight and propose. It cannot write, start, send, stop or answer anything, and it has no
other tools.

**What is kept.** In the base's state directory under `plugins/concierge/`, in files only you can read: the current
thread and earlier conversations (`archive_max`, `archive_days`), plans (7 days, at most 200) and the counts of the
last 14 days. Delete with "Delete" or "Delete all" in the sheet, or `orberad concierge forget --yes`. While a model
answers, the engine runs in an empty private directory that is removed afterwards. The engine program may keep its own
records and has its own terms.

- **A person confirms.** A plan runs only after one confirm by an owner device (a click or a key) or by
  `orberad concierge plan confirm` typed outside any agent. Stopping, removing and risky texts need a second tick, or
  `yes` typed in the terminal. An agent can neither confirm nor reach the routes.
- A confirm names the revision and a digest of what was shown. Each row is checked again right before its step, and
  every step goes through the base as the person who confirmed.
- A plan's text that the base would expand into other data (an `@kind:id` mention) is refused.
- Permission prompts and questions of agents are never answered.
- Text written by agents is redacted, capped and marked as data for the model; in the page it is text, never markup.
- The model reaches the read tools through a relay with a key made for that one question. Programs of your own user can
  read the key while the question runs; they gain the read tools and proposals that still need you.
- Every route is for the owner only. Questions are limited to 20 a minute, confirms to 6.

## Limits / not verified yet

- A server killed outright (`kill -9`) may leave an engine process running until its own time limit; its question and
  any plan in progress are shown as ended, and nothing is continued by itself.
- While an answer streams, a secret that only the whole answer shows as one may be visible in part until the answer is
  complete.
- `opencode` was checked (2.5.1) against a stand-in for the provider: the flags, the question and the output parse. Its
  use of the concierge's tools has not been checked with the real program.
- The tests start no real model: a script stands in for both engines.

## For other plugins

A browser service, two points for controls, a server service for the threads, a point for more engines, and three
read-only tools for agents (off by default): [docs/for-plugins.md](docs/for-plugins.md).

## Development

```sh
git clone https://github.com/Vasissualiyp/orberad-concierge && cd orberad-concierge
python -m venv .venv
.venv/bin/pip install -e "<orberad checkout>[dev]" -e ".[dev]"
.venv/bin/python -m pytest            # no PYTHONPATH needed
scripts/check fast                    # ruff, eslint, prettier, sizes, unit and JavaScript tests
scripts/check e2e                     # the browser tests (Playwright)
orberad plugin check .
```

The lint and JavaScript tests need Node. No test starts a real model or a real agent.

## Licence

AGPL-3.0-or-later. See [LICENSE](LICENSE).
