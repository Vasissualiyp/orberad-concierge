// The pure rules of a turn and of the composer: how the stream's events fold into one turn, what
// the lines under a question say and what an ask sends. No DOM, no imports.

export const MAX_Q = 4000;
export const EVENTS = [
  'turn',
  'delta',
  'tool',
  'link',
  'highlight',
  'plan',
  'segment',
  'error',
  'done',
  'snapshot',
];

const isStr = (v) => typeof v === 'string';

/** The window chip's text under the owner's message: the server's label, what was assumed, and the
 * zone when the device is somewhere else. */
export function windowLabel(win, deviceTz) {
  if (!win || !win.label) return '';
  const zone =
    win.tz && deviceTz && win.tz !== deviceTz
      ? ` · ${win.tz.split('/').pop().replace(/_/g, ' ')} time`
      : '';
  return win.label + (win.assumed ? ' · assumed ' + win.assumed : '') + zone;
}

const ENGINES = { claude: 'Claude', opencode: 'opencode' };
const modelName = (m) =>
  String(m || '')
    .split('/')
    .pop() || '';

/** The header chip `{text, tone, title}` from `avail` of the state route. */
export function engineChip(avail) {
  if (!avail) return { text: 'Concierge', tone: 'ok', title: '' };
  const title = avail.reason || '';
  if (avail.engine === 'offline') return { text: 'Offline: records only', tone: 'muted', title };
  const text = modelName(avail.model) || ENGINES[avail.engine] || avail.engine || 'Concierge';
  return { text, tone: avail.reason ? 'warn' : 'ok', title };
}

const clock = (h) => (h === 0 ? 'midnight' : h === 12 ? '12pm' : h > 12 ? h - 12 + 'pm' : h + 'am');

/** The three buttons of an empty thread (they fill the composer, never send). The hour is the last
 * full hour at least two hours ago. */
export function examplePrompts(now = new Date()) {
  const b = new Date(now.getTime() - 2 * 3600e3);
  b.setMinutes(0, 0, 0);
  const since =
    b.getDate() === now.getDate() ? clock(b.getHours()) : 'yesterday ' + clock(b.getHours());
  return [
    `What happened since ${since}?`,
    'Who needs me right now?',
    'What is each group working on?',
  ];
}

/** An empty turn as the view shows it. */
export const newTurn = (id, q, at) => ({
  id,
  q,
  at,
  spoken: false,
  state: 'running',
  engine: null,
  model: null,
  window: null,
  text: '',
  chips: {},
  tools: [],
  highlights: [],
  plans: [],
  planIds: [],
  error: null,
  cost_usd: null,
  ms: null,
  banner: null,
  notes: {},
});

/** A stored turn -> the model. */
export function fromTurn(t) {
  const m = newTurn(t.id, t.q || '', t.at);
  Object.assign(m, {
    spoken: t.spoken === true,
    state: t.state || 'done',
    engine: t.engine || null,
    model: t.model || null,
    window: t.window || null,
    text: t.answer || '',
    chips: { ...(t.chips || {}) },
    highlights: t.highlights || [],
    planIds: t.plans || [],
    error: t.error || null,
    cost_usd: t.cost_usd ?? null,
    ms: t.ms ?? null,
    banner: t.banner || null,
    notes: t.notes || {},
  });
  m.tools = (t.tools || []).map((x, i) => ({
    id: 'p' + i,
    name: x.name,
    label: x.label || x.name,
    ok: x.ok,
    ms: x.ms,
    state: x.ok === null ? 'start' : 'end',
  }));
  return m;
}

function upsert(list, item) {
  const i = list.findIndex((x) => x.id === item.id);
  if (i < 0) list.push(item);
  else list[i] = { ...list[i], ...item };
}

const FOLD = {
  turn(m, d) {
    Object.assign(m, {
      spoken: d.spoken === true,
      state: d.state || m.state,
      engine: d.engine,
      model: d.model,
      window: d.window || null,
    });
  },
  delta(m, d) {
    m.text += String(d.text || '');
  },
  // the final text of the answer, with the chips its tokens stand for
  segment(m, d) {
    m.text = String(d.text || '');
    m.chips = { ...(d.chips || {}) };
  },
  tool(m, d) {
    const t = { ...d };
    const old = m.tools.find((x) => x.id === d.id);
    if (!t.label) t.label = (old && old.label) || t.name;
    upsert(m.tools, t);
  },
  link(m, d) {
    if (d.id && d.target) m.chips[d.id] = d.target;
  },
  highlight(m, d) {
    m.highlights.push(d);
  },
  plan(m, d) {
    if (d.plan && d.plan.id) upsert(m.plans, d.plan);
  },
  error(m, d) {
    m.error = { code: d.code, message: d.message };
  },
  done(m, d) {
    Object.assign(m, {
      state: d.state || 'done',
      cost_usd: d.cost_usd ?? m.cost_usd,
      ms: d.ms ?? m.ms,
      banner: d.banner ?? m.banner,
    });
  },
  snapshot(m, d) {
    if (d.turn) Object.assign(m, fromTurn(d.turn));
  },
};

/** Fold one stream event into the turn model (mutates and returns it); unknown events are
 * ignored. */
export function applyEvent(m, type, data) {
  if (Object.hasOwn(FOLD, type)) FOLD[type](m, data || {});
  return m;
}

/** "4 steps · 9.1 s · $0.04" under a concierge turn; '' when there is nothing to say. */
export function activityLine(m) {
  const n = (m.tools || []).length,
    p = [];
  if (n) p.push(`${n} step${n === 1 ? '' : 's'}`);
  if (m.ms) p.push((m.ms / 1000).toFixed(1) + ' s');
  if (m.cost_usd > 0) p.push('$' + m.cost_usd.toFixed(2));
  return p.join(' · ');
}

/** "950 ms" or "1.2 s" for one step. */
export const stepTime = (ms) => (ms < 950 ? ms + ' ms' : (ms / 1000).toFixed(1) + ' s');

/** "Today: 12 questions · $0.41 of $5 · 3 plan steps" or ''. */
export function todayLine(t) {
  if (!t) return '';
  const p = [];
  if (t.turns) p.push(`${t.turns} question${t.turns === 1 ? '' : 's'}`);
  if (t.usd > 0)
    p.push('$' + t.usd.toFixed(2) + (t.caps && t.caps.usd ? ' of $' + t.caps.usd : ''));
  if (t.plan_steps) p.push(`${t.plan_steps} plan step${t.plan_steps === 1 ? '' : 's'}`);
  return p.length ? 'Today: ' + p.join(' · ') : '';
}

export const textOk = (v) => {
  const s = isStr(v) ? v.trim() : '';
  return s && s.length <= MAX_Q ? s : null;
};

/** The `ctx` of an ask: the view, the section and the open agent (unless the About chip was
 * removed). */
export function askCtx({ route, agent, section }, noAbout = false) {
  const ok = (v) => (isStr(v) && /^[a-z][a-z0-9-]{0,23}$/.test(v) ? v : null),
    out = {};
  if (ok(route)) out.route = route;
  if (isStr(agent) && agent && agent.length <= 200 && !noAbout) out.agent = agent;
  if (ok(section)) out.section = section;
  return out;
}

/** The /ask body; null when the text is not a question. */
export function askBody(text, at, refs, via, spoken) {
  const q = textOk(text);
  if (!q) return null;
  const out = { text: q, ctx: askCtx(at, at.noAbout), via };
  if (refs && refs.length) out.refs = refs;
  if (spoken === true) out.spoken = true;
  return out;
}

/** The plain text of a turn's answer with each token as its chip's label, for other plugins. */
export function segmentsOf(m) {
  const text = String(m.text || '').replace(/\[\[([^\]\n]{1,200})\]\]/g, (all, id) =>
    m.chips[id] ? m.chips[id].label : all,
  );
  return [{ seg: 0, text }];
}
