import test from 'node:test';
import assert from 'node:assert/strict';
import * as H from '../../src/orberad_concierge/static/highlight.js';
import { circleOf, fitCamera } from '../../src/orberad_concierge/static/graphlayer.js';

const T = (ref) => ({ kind: 'agent', ref });
const G = (id) => ({ kind: 'group', id });

test('replace drops earlier turns, add merges, same-turn events merge', () => {
  const m = H.hlApply(
    new Map(),
    { targets: [T('h/a'), G('g-1')], label: 'Near the door' },
    { turn: 'ct-1', at: 1000 },
  );
  assert.deepEqual([...m.keys()], ['a:h/a', 'g:g-1']);
  assert.equal(m.get('a:h/a').strength, 'primary');
  assert.equal(m.get('g:g-1').label, 'Near the door');
  const m2 = H.hlApply(
    m,
    { targets: [T('h/b')], mode: 'replace', strength: 'candidate' },
    { turn: 'ct-2', at: 2000 },
  );
  assert.deepEqual([...m2.keys()], ['a:h/b']);
  assert.equal(m2.get('a:h/b').strength, 'candidate');
  const m3 = H.hlApply(m2, { targets: [T('h/c')], mode: 'replace' }, { turn: 'ct-2', at: 2100 });
  assert.deepEqual(
    [...m3.keys()],
    ['a:h/b', 'a:h/c'],
    'a second event of the turn keeps the first',
  );
  const m4 = H.hlApply(m3, { targets: [T('h/d')], mode: 'add' }, { turn: 'ct-3', at: 3000 });
  assert.equal(m4.size, 3);
  assert.equal(m.size, 2, 'the input map is never mutated');
  const bad = [{ kind: 'weird', ref: 'x' }, { kind: 'agent' }, null];
  assert.equal(H.hlApply(new Map(), { targets: bad }, { turn: 't', at: 1 }).size, 0);
  assert.deepEqual(H.split(m4), { primary: ['a:h/c', 'a:h/d'], candidate: ['a:h/b'] });
  assert.deepEqual(H.split(new Map()), { primary: [], candidate: [] });
});

test('at most 30 (the newest stay), expiry after 30 minutes, agents and groups that left', () => {
  const many = Array.from({ length: 35 }, (_, i) => T(`h/k${i}`));
  const m = H.hlApply(new Map(), { targets: many.slice(0, 20) }, { turn: 't1', at: 1000 });
  const m2 = H.hlApply(m, { targets: many.slice(20), mode: 'add' }, { turn: 't1', at: 2000 });
  assert.equal(m2.size, H.HL_MAX);
  assert.ok(m2.has('a:h/k34') && !m2.has('a:h/k0') && m2.has('a:h/k5'));
  assert.equal(H.hlExpire(m2, 2000 + H.HL_TTL + 1).size, 0);
  assert.equal(H.hlExpire(m2, 1000 + H.HL_TTL + 1).size, 15, 'only the first event expired');
  assert.equal(H.hlExpire(m2, 2000).size, 30);
  const g = H.hlApply(
    new Map(),
    { targets: [T('h/a'), T('h/b'), G('g-1'), G('g-2')] },
    { turn: 't', at: 1 },
  );
  const left = H.hlGone(g, { refs: new Set(['h/a']), gids: new Set(['g-2']) });
  assert.deepEqual([...left.keys()], ['a:h/a', 'g:g-2']);
  assert.equal(H.hlGone(g, null), g);
});

test('pack and unpack for the session, the label of the bar', () => {
  const m = H.hlApply(
    new Map(),
    { targets: [T('h/a')], label: 'Blue shelf' },
    { turn: 't', at: 5 },
  );
  const back = H.hlUnpack(JSON.parse(JSON.stringify(H.hlPack(m))));
  assert.deepEqual([...back], [...m]);
  assert.equal(H.hlLabel(m), 'Blue shelf');
  assert.equal(H.hlUnpack('junk').size, 0);
  assert.equal(H.hlUnpack([{ nope: 1 }, null, 5]).size, 0);
  assert.equal(H.hlLabel(new Map()), '');
  const odd = { key: 'a:h/k', kind: 'agent', id: 'h/k', strength: 'weird', at: 1 };
  assert.equal(H.hlUnpack([odd]).get('a:h/k').strength, 'primary');
});

test('frameDecision: off-screen primaries frame; hidden, mid-drag, a recent pan, and so on do not', () => {
  const base = { on: true, off: true, primary: 2, autoFrame: true, movedAt: 0, now: 10000 };
  assert.deepEqual(H.frameDecision(base), { frame: true, snap: false, why: 'off-screen' });
  assert.equal(H.frameDecision({ ...base, on: false }).why, 'hidden');
  assert.equal(H.frameDecision({ ...base, drag: true }).why, 'drag');
  assert.equal(
    H.frameDecision({ ...base, drag: true, force: true }).frame,
    false,
    'never mid-drag',
  );
  assert.equal(H.frameDecision({ ...base, movedAt: 6001 }).why, 'moved');
  assert.equal(H.frameDecision({ ...base, movedAt: 6000 }).frame, true, 'exactly 4 s after');
  assert.equal(H.frameDecision({ ...base, autoFrame: false }).why, 'auto-off');
  assert.equal(H.frameDecision({ ...base, primary: 0 }).why, 'candidates');
  assert.equal(H.frameDecision({ ...base, off: false }).why, 'visible');
  const forced = { force: true, primary: 0, off: false, autoFrame: false, movedAt: 9999 };
  assert.equal(H.frameDecision({ ...base, ...forced }).frame, true);
});

test('frameDecision: reduced motion snaps instead of gliding', () => {
  const base = { on: true, off: true, primary: 1, now: 9e3 };
  assert.equal(H.frameDecision({ ...base, reduced: true }).snap, true);
  assert.equal(H.frameDecision({ ...base, reduced: false }).snap, false);
  assert.equal(H.frameDecision({ force: true, reduced: true }).snap, true);
});

test('the graph layer: circles of the items and a camera that holds them without zooming in', () => {
  const ctx = {
    anchor: (ref) => (ref === 'h/a' ? { x: 0, y: 0, rad: 14 } : null),
    model: { circles: new Map([['g-1', { x: 1000, y: 0, r: 100 }]]) },
  };
  const a = circleOf(ctx, { kind: 'agent', id: 'h/a' });
  const g = circleOf(ctx, { kind: 'group', id: 'g-1' });
  assert.deepEqual(a, { x: 0, y: 0, r: 22 });
  assert.equal(circleOf(ctx, { kind: 'agent', id: 'h/gone' }), null);
  assert.equal(circleOf(ctx, { kind: 'group', id: 'g-9' }), null);
  const free = { left: 0, top: 0, right: 600, bottom: 400 };
  const camera = fitCamera([a, g], { x: 0, y: 0, k: 2 }, free);
  for (const c of [a, g]) {
    for (const edge of [c.x - c.r, c.x + c.r]) {
      const x = edge * camera.k + camera.x;
      assert.ok(x >= 0 && x <= 600, String(x));
    }
  }
  assert.equal(fitCamera([a], { x: 0, y: 0, k: 0.5 }, free).k, 0.5, 'never zooms in');
});
