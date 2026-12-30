import test from 'node:test';
import assert from 'node:assert/strict';
import * as C from '../../src/orberad_concierge/static/chips.js';

const card = (ref, extra = {}) => [
  ref,
  { ref, sid: ref.slice(-6), host: ref.split('/')[0], state: 'working', ...extra },
];
const env = {
  cards: new Map([card('box1/claude-c1d2e3'), card('box2/claude-c4d5e6', { state: 'done' })]),
  groups: new Map([['g-docs', { id: 'g-docs', name: 'docs' }]]),
  pages: { timeline: '/app/timeline' },
};
const agent = (ref, label = 'a') => ({ kind: 'agent', ref, sid: ref.slice(-6), label });

test('tokenize: only tokens with a chip become chips, everything else stays text', () => {
  const chips = { L1: { kind: 'settings' }, 'A:c1d2e3': agent('box1/claude-c1d2e3') };
  assert.deepEqual(
    C.tokenize('See [[L1]] and [[A:c1d2e3]].', chips).map((t) => t.id ?? t.v),
    ['See ', 'L1', ' and ', 'A:c1d2e3', '.'],
  );
  const stray = '[[L9]] [[X1]] @agent:zz [[L]] <b>';
  assert.deepEqual(C.tokenize(stray, chips), [{ t: 'text', v: stray }]);
  assert.deepEqual(C.tokenize('', chips), []);
  assert.deepEqual(C.tokenize('[[L1]][[L1]]', chips).length, 2);
  assert.deepEqual(C.tokenize('[[L1]]', {}), [{ t: 'text', v: '[[L1]]' }]);
});

test('resolveChip: agent, group, settings and timeline', () => {
  const a = C.resolveChip('A:c1d2e3', agent('box1/claude-c1d2e3', 'c1d2e3'), env);
  assert.equal(a.ok, true);
  assert.deepEqual(a.go, { agent: 'box1/claude-c1d2e3' });
  assert.match(a.aria, /Open agent c1d2e3 \(working, box1\)/);
  assert.equal(a.state, 'working');
  const g = C.resolveChip('G:g-docs', { kind: 'group', id: 'g-docs', label: 'docs' }, env);
  assert.deepEqual(g.go, { act: 'group', gid: 'g-docs' });
  assert.equal(g.icon, 'folder');
  const s = C.resolveChip('L1', { kind: 'settings', label: 'Settings' }, env);
  assert.deepEqual(s.go, { act: 'settings' });
  const t = {
    kind: 'timeline',
    scope: 'group:g-docs',
    since: '2031-02-15T13:00:00-05:00',
    until: '2031-02-15T16:25:00-05:00',
    label: 'Timeline',
  };
  assert.deepEqual(C.resolveChip('L2', t, env).go, { route: '/app/timeline/group%3Ag-docs' });
  assert.deepEqual(C.resolveChip('L2', { ...t, scope: null }, env).go, { route: '/app/timeline' });
});

test('resolveChip rejects what it cannot open, with the reason', () => {
  const reason = (chip, e = env) => C.resolveChip('L1', chip, e).reason;
  assert.match(reason(agent('box1/claude-gone')), /no longer in the fleet/);
  assert.match(reason(agent('no-slash')), /unknown/);
  assert.match(reason(agent('a/b/c')), /unknown/);
  assert.match(reason({ kind: 'group', id: 'g-old', label: 'x' }), /group is gone/);
  assert.match(reason({ kind: 'session' }), /unknown/);
  assert.match(reason(null), /unknown/);
  const t = { kind: 'timeline', since: '2031-02-15T13:00:00Z', until: '2031-02-15T12:00:00Z' };
  assert.match(reason(t), /unknown/);
  assert.match(reason({ ...t, until: '2031-02-15T14:00:00' }), /unknown/, 'without an offset');
  const ok = { ...t, until: '2031-02-15T14:00:00Z' };
  assert.equal(reason(ok), null);
  assert.match(reason({ ...ok, scope: 'desk?door=2' }), /unknown/);
  assert.match(reason(ok, { ...env, pages: { timeline: null } }), /not available here/);
  const inert = C.resolveChip('L1', agent('box1/claude-gone', 'x'), env);
  assert.deepEqual([inert.ok, inert.go], [false, null]);
  assert.equal(
    C.resolveChip('L1', agent('box1/claude-c1d2e3', 'a\u0007b'), env).label,
    'c1d2e3'.slice(-6),
    'a label with control characters is not shown',
  );
  assert.equal(
    C.resolveChip('L1', agent('box1/claude-c1d2e3', 'x'.repeat(61)), env).label,
    'c1d2e3',
  );
});

test('menuTarget: only agent and host chips have a menu', () => {
  assert.equal(C.menuTarget(agent('box1/claude-c1d2e3')), 'agent:box1/claude-c1d2e3');
  assert.equal(C.menuTarget({ kind: 'host', name: 'box1' }), 'host:box1');
  for (const t of [null, { kind: 'group', id: 'g' }, { kind: 'timeline' }, { kind: 'agent' }])
    assert.equal(C.menuTarget(t), null);
});

test('longPress fires after 500 ms, is cancelled by a move over 8 px or a lift', () => {
  const timers = [];
  const timer = (fn, ms) => {
    timers.push({ fn, ms, live: true });
    return timers.length;
  };
  const cancel = (i) => (timers[i - 1].live = false);
  const fired = [];
  const lp = C.longPress({ timer, cancel, onFire: (x, y) => fired.push([x, y]) });
  lp.start(10, 20);
  assert.equal(timers[0].ms, 500);
  lp.move(14, 24); // 5.7 px: still a press
  timers[0].fn();
  assert.deepEqual(fired, [[10, 20]]);
  assert.equal(lp.end(), true);
  assert.equal(lp.end(), false);
  lp.start(0, 0);
  lp.move(9, 0); // > 8 px: it is a scroll
  assert.equal(timers[1].live, false);
  assert.equal(lp.end(), false);
  lp.start(0, 0);
  assert.equal(lp.end(), false);
  assert.equal(timers[2].live, false); // lifted early
  assert.equal(fired.length, 1);
  assert.equal(C.LONG_MS, 500);
});

test('an agent is named by its name, else its title cut short, else its id', () => {
  assert.equal(C.agentName({ name: 'alice', title: 'tidy the parser' }, 'aa0001'), 'alice');
  const long = 'write down what is left to do in the parser and the loader';
  assert.equal(C.agentName({ title: long }, 'aa0001'), long.slice(0, 39) + '…');
  assert.equal(C.agentName({ title: '  ' }, 'aa0001'), 'aa0001');
  assert.equal(C.agentName(undefined, 'aa0001'), 'aa0001');
});
