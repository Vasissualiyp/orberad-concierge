// What the concierge highlights: the set itself (replace or add, at most 30, gone after half an
// hour or when the agent leaves the fleet), when the graph is moved to show it, and the controller
// that keeps the set for the whole page. The pure part needs no DOM.

export const HL_MAX = 30,
  HL_TTL = 30 * 60e3;
const HOLD_MS = 4000; // the graph is left alone this long after the owner's own pan or zoom
const SWEEP_MS = 30000;
const STORE = 'orberad.concierge.hl';
export const FRAME_OPTION = 'orberad.concierge.frame';

const isStr = (v) => typeof v === 'string';
const keyOf = (t) =>
  t && t.kind === 'agent' && isStr(t.ref)
    ? 'a:' + t.ref
    : t && t.kind === 'group' && isStr(t.id)
      ? 'g:' + t.id
      : null;

const trim = (m) => {
  while (m.size > HL_MAX) {
    let k0 = null,
      at0 = Infinity;
    for (const [k, v] of m)
      if (v.at < at0) {
        at0 = v.at;
        k0 = k;
      }
    m.delete(k0);
  }
  return m;
};

/** A `highlight` event: mode replace drops the items of earlier turns, add merges; at most 30 (the
 * newest stay). Every function returns a new Map key -> {kind, id, strength, label, turn, at}. */
export function hlApply(items, ev, { turn, at }) {
  const m = new Map(
    ev && ev.mode === 'add' ? items : [...items].filter(([, v]) => v.turn === turn),
  );
  const strength = ev && ev.strength === 'candidate' ? 'candidate' : 'primary';
  for (const t of (ev && ev.targets) || []) {
    const k = keyOf(t);
    if (!k) continue;
    const id = t.kind === 'agent' ? t.ref : t.id;
    m.set(k, { kind: t.kind, id, strength, label: String(ev.label || ''), turn, at });
  }
  return trim(m);
}

export const hlExpire = (items, now) => new Map([...items].filter(([, v]) => now - v.at <= HL_TTL));

/** Drop the items whose agent left the fleet or whose group is gone; `live` = {refs: Set,
 * gids: Set} (null: nothing known, keep). */
export const hlGone = (items, live) =>
  !live
    ? items
    : new Map(
        [...items].filter(([, v]) =>
          v.kind === 'agent' ? live.refs.has(v.id) : live.gids.has(v.id),
        ),
      );

export const hlPack = (items) => [...items].map(([key, v]) => ({ key, ...v }));

export function hlUnpack(arr) {
  const m = new Map();
  if (!Array.isArray(arr)) return m;
  for (const v of arr) {
    const ok =
      v &&
      isStr(v.key) &&
      (v.kind === 'agent' || v.kind === 'group') &&
      isStr(v.id) &&
      Number.isFinite(v.at);
    if (!ok) continue;
    m.set(v.key, {
      kind: v.kind,
      id: v.id,
      strength: v.strength === 'candidate' ? 'candidate' : 'primary',
      label: String(v.label || ''),
      turn: String(v.turn || ''),
      at: v.at,
    });
  }
  return trim(m);
}

export const hlLabel = (items) => {
  const v = [...items.values()].filter((x) => x.label);
  return (v.find((x) => x.strength === 'primary') || v[0] || { label: '' }).label;
};

/** The primary and the candidate keys (`a:host/key`, `g:gid`). */
export const split = (items) => {
  const out = { primary: [], candidate: [] };
  for (const [k, v] of items) out[v.strength === 'primary' ? 'primary' : 'candidate'].push(k);
  return out;
};

/** Whether to move the graph. `off`: some highlighted item is outside the free band; `force`: the
 * Frame button (candidates too, even when all are in view, but never mid-drag). */
export function frameDecision({
  on = true,
  drag = false,
  off = false,
  force = false,
  autoFrame = true,
  primary = 0,
  movedAt = 0,
  now = 0,
  reduced = false,
} = {}) {
  const no = (why) => ({ frame: false, snap: reduced, why });
  if (!on) return no('hidden');
  if (drag) return no('drag');
  if (force) return { frame: true, snap: reduced, why: 'frame' };
  if (!autoFrame) return no('auto-off');
  if (!primary) return no('candidates');
  if (!off) return no('visible');
  if (now - movedAt < HOLD_MS) return no('moved');
  return { frame: true, snap: reduced, why: 'off-screen' };
}

/** Whether the owner wants highlighted agents framed on their own (a device option). */
export function autoFrame() {
  try {
    return localStorage.getItem(FRAME_OPTION) !== 'false';
  } catch {
    return true;
  }
}

function load() {
  try {
    return hlExpire(hlUnpack(JSON.parse(sessionStorage.getItem(STORE) || 'null')), Date.now());
  } catch {
    return new Map();
  }
}

/**
 * The set of the page: in the state slice `x.concierge` under `hl`, mirrored to sessionStorage.
 * A graph layer registers a framer; without one that takes it, the list reveals the first agent.
 */
export function createHighlights(sdk) {
  const slice = sdk.state.slice('x.concierge');
  const listeners = new Set();
  const framers = new Set();
  let items = load();

  function publish() {
    slice.set({ ...(slice.get() || {}), hl: hlPack(items) });
    try {
      sessionStorage.setItem(STORE, JSON.stringify(hlPack(items)));
    } catch {
      // without storage the set lasts until the page is loaded again
    }
  }
  function set(next) {
    const refs = new Set([...items.values(), ...next.values()].map((v) => v.id));
    items = next;
    publish();
    sdk.badges.refresh([...refs]);
    for (const fn of listeners) fn(items);
  }
  function sweep() {
    let next = hlExpire(items, Date.now());
    const fleet = sdk.state.get().fleet;
    if (Object.keys(fleet?.cards || {}).length) {
      const gids = new Set((fleet.groups || []).map((g) => g.id));
      next = hlGone(next, { refs: new Set(Object.keys(fleet.cards)), gids });
    }
    if (next.size !== items.size) set(next);
  }
  /** Show the highlighted items: the graph if one takes it, else the list's first agent. */
  function frame(force = false) {
    const { primary, candidate } = split(items);
    const keys = force ? [...primary, ...candidate] : primary;
    if (!keys.length) return;
    let taken = false;
    for (const framer of framers) taken = framer(items, force) || taken;
    const first = keys.find((k) => k.startsWith('a:'));
    if (!taken && first && (force || autoFrame()))
      sdk.events.emit('list.reveal', { ref: first.slice(2) });
  }

  publish();
  setInterval(sweep, SWEEP_MS);
  sdk.state.subscribe((s) => s.fleet?.rev, sweep);
  return {
    items: () => items,
    apply(ev, turn) {
      set(hlApply(items, ev, { turn, at: Date.now() }));
      // the graph or list may still be mounting after a chip click
      if (items.size) setTimeout(() => frame(false), 50);
    },
    replace: (targets, label) => {
      const ev = { targets, mode: 'replace', label };
      set(hlApply(new Map(), ev, { turn: 'chip', at: Date.now() }));
      setTimeout(() => frame(true), 50);
    },
    clear: () => set(new Map()),
    frame,
    onChange(fn) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    addFramer(fn) {
      framers.add(fn);
      return () => framers.delete(fn);
    },
  };
}
