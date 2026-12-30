// The settings sheet: what goes to a model and whether it does, the engines, today's counts, the
// options of this device, the earlier conversations and "Continue as a real agent". What sends
// data or names a program is set in config.toml and only shown here.

import { openArchiveList } from './archive.js';
import { autoFrame, FRAME_OPTION } from './highlight.js';
import { commandsFrom, setCommandsFrom } from './menu.js';
import { BASE } from './shared.js';
import { button, el, viaOf } from './thread.js';
import { todayLine } from './turnlogic.js';

const SENT =
  'When model use is on, each question sends to the chosen engine: your question, the last few ' +
  'questions and answers of this thread, the current time and zone, a short digest of the fleet ' +
  '(agent names, states, titles, places, group names), and whatever the model reads through the ' +
  'concierge’s read tools (agent titles, recent prompts and replies, group descriptions, ' +
  'activity). Secrets that look like keys or passwords are replaced before sending. Nothing is ' +
  'sent while model use is off.';

const MODEL = '[A-Za-z0-9._:\\/@\\-]{0,80}';
const ENGINES = { claude: 'Claude', opencode: 'opencode' };

const section = (title, ...kids) => el('section', 'cc-sec', el('h3', '', title), ...kids);
const hint = (text) => el('p', 'field-hint', text);
const field = (label, control) => el('label', 'field', el('span', 'cc-plabel', label), control);

function select(value, options, label) {
  const out = el(
    'select',
    'cc-select',
    ...options.map(([v, text]) => {
      const option = el('option', '', text);
      option.value = v;
      return option;
    }),
  );
  out.value = value;
  if (label) out.setAttribute('aria-label', label);
  return out;
}

function textInput(value, attrs) {
  const out = el('input');
  out.type = 'text';
  out.value = value;
  for (const [k, v] of Object.entries(attrs)) out.setAttribute(k, v);
  return out;
}

function check(label, checked, change) {
  const input = el('input');
  input.type = 'checkbox';
  input.checked = checked;
  input.addEventListener('change', () => change(input.checked));
  return el('label', 'cc-pack', input, el('span', '', label));
}

/** A value that only config.toml sets. */
function fixed(label, value) {
  return el(
    'div',
    'cc-fixed',
    el('span', '', label),
    el('b', '', value),
    el('span', 'field-hint', 'in config.toml'),
  );
}

/** Save one setting; a refusal is said and the control goes back to what is in force. */
function saver(ctx, settings) {
  return async (name, value, restore) => {
    try {
      const done = await ctx.sdk.api.post(`${BASE}/settings`, { [name]: value }, { via: 'click' });
      Object.assign(settings, done.settings);
      ctx.sdk.ui.toast('Saved');
      await ctx.reload();
    } catch (error) {
      restore();
      ctx.sdk.ui.toast(error.message, { tone: 'error' });
    }
  };
}

function text(save, settings, name, attrs) {
  const out = textInput(settings[name] || '', attrs);
  out.addEventListener('change', () => {
    if (!out.checkValidity()) return out.reportValidity();
    void save(name, out.value.trim(), () => (out.value = settings[name] || ''));
  });
  return out;
}

function engineOrder(save, settings) {
  const order = settings.engine_order || [];
  const known = [...new Set(['claude', 'opencode', ...order.filter((n) => n !== 'offline')])];
  const options = known.map((n) => [n, ENGINES[n] || n]);
  const first = select(order[0] || 'claude', options, 'First engine');
  const second = select(order[1] || '', [['', 'none'], ...options], 'Second engine');
  const changed = () => {
    const next = [first.value, second.value].filter((v, i, all) => v && all.indexOf(v) === i);
    void save('engine_order', next, () => {
      first.value = order[0] || 'claude';
      second.value = order[1] || '';
    });
  };
  first.addEventListener('change', changed);
  second.addEventListener('change', changed);
  return el('div', 'cc-two', field('Try first', first), field('Then', second));
}

function modelUse(settings) {
  return section('Model use', fixed('Model use', settings.models_on ? 'on' : 'off'), hint(SENT));
}

function engines(save, settings) {
  const model = { pattern: MODEL, maxlength: '80', placeholder: 'the program’s default' };
  const tools = check('Offer concierge tools to agents', settings.tools_for_agents, (on) =>
    save('tools_for_agents', on, () => (tools.firstChild.checked = !on)),
  );
  return section(
    'Answers',
    engineOrder(save, settings),
    field('Claude model', text(save, settings, 'claude_model', model)),
    fixed('opencode model', settings.opencode_model || 'not set'),
    tools,
    hint('Takes effect for agents started after this.'),
    field(
      'Time zone',
      text(save, settings, 'timezone', { placeholder: 'system', maxlength: '64' }),
    ),
  );
}

function device(hosts) {
  const from = select(
    commandsFrom(),
    [['other', 'another machine'], ...hosts.map((n) => [n, n])],
    'Commands are for',
  );
  from.addEventListener('change', () => setCommandsFrom(from.value));
  return section(
    'This device',
    check('Frame highlighted agents automatically', autoFrame(), (on) => {
      try {
        localStorage.setItem(FRAME_OPTION, String(on));
      } catch {
        // without storage it stays on
      }
    }),
    field('Commands are for', from),
  );
}

async function promote(ctx, kind, via) {
  const ok = await ctx.sdk.ui.confirm({
    title: 'Continue as a real agent',
    body:
      `Start a real ${kind} agent that continues this conversation. It is a normal agent: it ` +
      'can run shell commands and use the fleet tools without plan cards. It never answers ' +
      'other agents’ permission prompts. You can return to quick mode at any time.',
    confirmLabel: 'Start the agent',
  });
  if (!ok) return false;
  try {
    await ctx.sdk.api.post(`${BASE}/promote`, { kind }, { via });
    await ctx.reload();
    return true;
  } catch (error) {
    ctx.sdk.ui.toast(error.message, { tone: 'error' });
    return false;
  }
}

function realAgent(ctx, save, state, close) {
  const promoted = state.thread.promoted;
  const kind = select(
    state.settings.promote_kind,
    [
      ['claude', 'Claude'],
      ['opencode', 'opencode'],
    ],
    'Kind of agent',
  );
  kind.addEventListener('change', () =>
    save('promote_kind', kind.value, () => (kind.value = state.settings.promote_kind)),
  );
  const go = button('btn', 'Continue as a real agent', (e) => {
    void promote(ctx, kind.value, viaOf(e)).then((done) => done && close());
  });
  go.disabled = !!promoted || !!state.running;
  const model = { pattern: MODEL, maxlength: '80', placeholder: 'the program’s default' };
  return section(
    'Real agent',
    field('Model of the agent', text(save, state.settings, 'promote_model', model)),
    el('div', 'cc-promote', kind, go),
    promoted ? hint(`The concierge already runs as agent ${promoted.sid}.`) : null,
  );
}

/**
 * @param {{sdk, state: object, reload(): Promise<void>, deps?: object}} ctx `state` is what the
 *   state route said; `deps` draw the turns of an earlier conversation
 */
export async function openSettings(ctx) {
  const { sdk } = ctx;
  const body = el('div', 'cc-set');
  const sheet = sdk.ui.sheet('Concierge settings', body);
  let state = ctx.state;
  try {
    state = await sdk.api.get(`${BASE}/state`); // today's counts follow the last question
  } catch (error) {
    if (!state) return body.append(el('p', 'cc-err', error.message));
  }
  const save = saver(ctx, state.settings);
  const today = todayLine(state.today);
  const earlier = button('btn', 'Earlier conversations', () =>
    openArchiveList({ ...ctx, back: () => openSettings(ctx) }),
  );
  body.append(
    modelUse(state.settings),
    engines(save, state.settings),
    section('Today', hint(today || 'Nothing asked today.')),
    device(state.command_hosts || []),
    section('Earlier conversations', el('div', 'cc-promote', earlier)),
    realAgent(ctx, save, state, sheet.close),
  );
}
