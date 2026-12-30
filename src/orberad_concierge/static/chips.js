// The chips of an answer: the tokens in its text, what each stands for in the live fleet, and the
// button that shows it. Chips are built from typed fields; nothing from the server is ever markup
// or an address. The pure part needs no DOM.

export const TOKEN = /\[\[(L\d{1,3}|A:[0-9a-f]{4,12}|G:[A-Za-z0-9._-]{1,120})\]\]/g;
export const LONG_MS = 500,
  SLOP = 8;
const REF = /^[^/\s]+\/[^/\s]+$/;
const ID = /^[^/\s]{1,120}$/;
const LABEL_MAX = 60;
const OFFSET = /(Z|[+-]\d\d:?\d\d)$/;
const ICON = { group: 'folder', timeline: 'graph', settings: 'gear' };

const isStr = (v) => typeof v === 'string';
const CONTROL = /[\u0000-\u001f\u007f]/; // eslint-disable-line no-control-regex
const str = (v, max, re) => {
  const ok = isStr(v) && v.length >= 1 && v.length <= max && !CONTROL.test(v);
  return ok && (!re || re.test(v)) ? v : null;
};

/** A text -> [{t:'text', v} | {t:'chip', id, chip}]; a token without a chip stays text. */
export function tokenize(text, chips = {}) {
  const out = [],
    s = String(text ?? '');
  const push = (v) => {
    if (!v) return;
    const last = out[out.length - 1];
    if (last && last.t === 'text') last.v += v;
    else out.push({ t: 'text', v });
  };
  let i = 0;
  for (const m of s.matchAll(TOKEN)) {
    push(s.slice(i, m.index));
    i = m.index + m[0].length;
    if (Object.hasOwn(chips, m[1])) out.push({ t: 'chip', id: m[1], chip: chips[m[1]] });
    else push(m[0]);
  }
  push(s.slice(i));
  return out;
}

const within = (env, ref) => !!(env.cards && env.cards.has(ref));
const groupOf = (env, chip) => (env.groups && env.groups.get(chip.id)) || null;

function timelineOk(c) {
  if (![c.since, c.until].every((t) => isStr(t) && OFFSET.test(t))) return false;
  if (!(Date.parse(c.since) < Date.parse(c.until))) return false;
  return c.scope == null || /^group:[\w.-]{1,64}$/.test(c.scope) || REF.test(c.scope);
}

/** What a person calls an agent: its name, else its title cut short, else its id. */
export function agentName(card, sid) {
  const title = String(card?.title ?? '').trim();
  return card?.name || (title.length > 40 ? title.slice(0, 39) + '…' : title) || sid;
}

/** Why a chip cannot be opened (null = it can): a referent that left the fleet, a page this
 * install lacks, or a chip that is not one of ours. */
function inertReason(c, env = {}) {
  if (!c || !['agent', 'group', 'timeline', 'settings'].includes(c.kind)) return 'unknown link';
  if (c.kind === 'agent') {
    if (!str(c.ref, 200, REF)) return 'unknown link';
    return within(env, c.ref) ? null : 'this agent is no longer in the fleet';
  }
  if (c.kind === 'group') {
    if (!str(c.id, 120, ID)) return 'unknown link';
    return groupOf(env, c) ? null : 'this group is gone';
  }
  if (c.kind === 'timeline') {
    if (!timelineOk(c)) return 'unknown link';
    return env.pages && env.pages.timeline ? null : 'the timeline is not available here';
  }
  return null;
}

/** Where a chip leads: `{route}`, `{act: 'group'|'settings'}` or null. The browser alone decides
 * the address. */
function target(c, env) {
  if (c.kind === 'group') return { act: 'group', gid: c.id };
  if (c.kind === 'settings') return { act: 'settings' };
  if (c.kind === 'agent') return { agent: c.ref };
  const scope = c.scope ? '/' + encodeURIComponent(c.scope) : '';
  return { route: env.pages.timeline + scope };
}

/** What a chip is, from the chip of the turn and the live fleet:
 * {ok, reason, kind, icon, label, aria, go, state}. env: {cards: Map ref->card,
 * groups: Map id->row, pages: {timeline: route|null}}. */
export function resolveChip(id, chip, env = {}) {
  const kind = chip && isStr(chip.kind) ? chip.kind : 'link';
  const label = (chip && str(chip.label, LABEL_MAX)) || (chip && str(chip.sid, 40)) || 'link';
  const icon = ICON[kind] || null;
  const reason = inertReason(chip, env);
  if (reason) {
    return { id, ok: false, reason, kind, icon, label, aria: `${label} (${reason})`, go: null };
  }
  const out = { id, ok: true, reason: null, kind, icon, label, aria: 'Open ' + label };
  if (kind === 'agent') {
    const card = env.cards.get(chip.ref);
    const sid = str(chip.sid, 40);
    // an answer that names an agent by its id says nothing to a person
    if (sid && label === sid && !chip.exact) out.label = agentName(card, sid);
    out.state = card.state;
    const id = sid && out.label !== sid ? `, id ${sid}` : '';
    out.aria = `Open agent ${out.label}${id} (${card.word || card.state}, ${card.host})`;
  }
  if (kind === 'group') out.aria = `Open group ${label}`;
  out.go = target(chip, env);
  return out;
}

/** The `target=` of the commands route for a chip, or null when it has no menu. */
export function menuTarget(c) {
  if (!c) return null;
  if (c.kind === 'agent' && str(c.ref, 200, REF)) return 'agent:' + c.ref;
  if (c.kind === 'host' && str(c.name, 64)) return 'host:' + c.name;
  return null;
}

/** A press that fires after `ms` unless the pointer travels more than `slop` px or lifts first.
 * `end()` says whether it fired (the click that follows must be swallowed). */
export function longPress({
  ms = LONG_MS,
  slop = SLOP,
  timer = setTimeout,
  cancel = clearTimeout,
  onFire,
}) {
  let t = 0,
    x0 = 0,
    y0 = 0,
    fired = false;
  const stop = () => {
    if (t) cancel(t);
    t = 0;
  };
  return {
    start(x, y) {
      stop();
      fired = false;
      x0 = x;
      y0 = y;
      t = timer(() => {
        t = 0;
        fired = true;
        onFire(x0, y0);
      }, ms);
    },
    move(x, y) {
      if (t && Math.hypot(x - x0, y - y0) > slop) stop();
    },
    end() {
      stop();
      const f = fired;
      fired = false;
      return f;
    },
    cancel: stop,
  };
}

function menuKeys(b, open) {
  b.addEventListener('keydown', (e) => {
    if (e.key !== 'ContextMenu' && !(e.key === 'F10' && e.shiftKey)) return;
    e.preventDefault();
    e.stopPropagation();
    const q = b.getBoundingClientRect();
    open(q.left, q.bottom + 4);
  });
}

// the command menu: right click, long press (touch), ContextMenu key / Shift+F10
function attachMenu(b, open) {
  let swallow = false,
    touch = false;
  const lp = longPress({
    onFire: (x, y) => {
      swallow = true;
      open(x, y);
    },
  });
  b.addEventListener('pointerdown', (e) => {
    swallow = false;
    touch = e.pointerType !== 'mouse';
    if (touch) lp.start(e.clientX, e.clientY);
  });
  b.addEventListener('pointermove', (e) => lp.move(e.clientX, e.clientY));
  for (const type of ['pointerup', 'pointercancel'])
    b.addEventListener(type, () => {
      lp.end();
      if (type === 'pointercancel') swallow = false;
    });
  b.addEventListener(
    'click',
    (e) => {
      if (!swallow) return;
      swallow = false;
      e.stopImmediatePropagation();
    },
    true,
  );
  b.addEventListener('contextmenu', (e) => {
    e.preventDefault();
    if (!touch) open(e.clientX, e.clientY);
  });
  menuKeys(b, open);
}

/** The button of a chip. deps: {sdk, env() -> resolve env, open(resolved), menu(info)}. */
export function chipButton(id, chip, deps) {
  const r = resolveChip(id, chip, deps.env());
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'cc-chip' + (r.ok ? '' : ' inert');
  b.dataset.chip = id;
  b.dataset.kind = r.kind;
  if (r.state) b.dataset.state = r.state;
  b.setAttribute('aria-label', r.aria);
  b.title = r.ok ? r.aria : r.reason;
  if (!r.ok) b.setAttribute('aria-disabled', 'true');
  const mark = r.icon ? deps.sdk.ui.icon(r.icon) : document.createElement('i');
  if (!r.icon) mark.className = 'cc-dot';
  const label = document.createElement('span');
  label.className = 'cc-lab';
  label.textContent = r.label;
  b.append(mark, label);
  if (!r.ok) return b;
  const target_ = menuTarget(chip);
  if (target_) {
    attachMenu(b, (x, y) => deps.menu({ target: target_, anchor: b, x, y, go: r.go }));
  }
  b.addEventListener('click', () => deps.open(r));
  return b;
}
