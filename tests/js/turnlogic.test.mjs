import test from 'node:test';
import assert from 'node:assert/strict';
import * as L from '../../src/orberad_concierge/static/turnlogic.js';

test('windowLabel adds the assumption and the zone', () => {
  assert.equal(L.windowLabel({ label: '14:00–16:25 today' }), '14:00–16:25 today');
  assert.equal(
    L.windowLabel({
      label: '14:00–08:20 yesterday',
      assumed: 'yesterday 14:00 (it is 08:20 now)',
    }),
    '14:00–08:20 yesterday · assumed yesterday 14:00 (it is 08:20 now)',
  );
  assert.equal(
    L.windowLabel({ label: '14:00–16:25 today', tz: 'America/New_York' }, 'Europe/Paris'),
    '14:00–16:25 today · New York time',
  );
  assert.equal(L.windowLabel({ label: 'x', tz: 'UTC' }, 'UTC'), 'x');
  assert.equal(L.windowLabel(null), '');
});

test('engineChip: a model, a fallback with its reason, offline and nothing', () => {
  assert.deepEqual(L.engineChip({ engine: 'claude', model: 'small' }), {
    text: 'small',
    tone: 'ok',
    title: '',
  });
  assert.equal(L.engineChip({ engine: 'claude', model: '' }).text, 'Claude');
  assert.equal(L.engineChip({ engine: 'opencode', model: 'example/small' }).text, 'small');
  const fallback = L.engineChip({ engine: 'opencode', model: '', reason: 'claude is not here' });
  assert.deepEqual([fallback.tone, fallback.title], ['warn', 'claude is not here']);
  assert.deepEqual(L.engineChip({ engine: 'offline', reason: 'model use is off' }), {
    text: 'Offline: records only',
    tone: 'muted',
    title: 'model use is off',
  });
  assert.equal(L.engineChip(null).text, 'Concierge');
});

test('examplePrompts: the hour is the last full hour at least two hours ago', () => {
  const p = L.examplePrompts(new Date(2031, 1, 15, 16, 25));
  assert.deepEqual(p, [
    'What happened since 2pm?',
    'Who needs me right now?',
    'What is each group working on?',
  ]);
  const first = (h, m) => L.examplePrompts(new Date(2031, 1, 15, h, m))[0];
  assert.equal(first(0, 45), 'What happened since yesterday 10pm?');
  assert.equal(first(17, 0), 'What happened since 3pm?');
  assert.equal(first(2, 0), 'What happened since midnight?');
});

test('turn model: stream events build the text, tools, chips, highlights and plans', () => {
  const m = L.newTurn('ct-1', 'how is the build?', '2031-02-15T16:25:30-05:00');
  const window = { label: '14:00–16:25 today', since: 'a', until: 'b' };
  L.applyEvent(m, 'turn', { state: 'running', engine: 'claude', model: 'small', window });
  assert.equal(m.engine, 'claude');
  assert.equal(m.window.label, '14:00–16:25 today');
  L.applyEvent(m, 'tool', { id: 't1', name: 'activity', label: 'Reading history', state: 'start' });
  L.applyEvent(m, 'tool', { id: 't1', name: 'activity', state: 'end', ok: true, ms: 310 });
  assert.deepEqual(m.tools, [
    { id: 't1', name: 'activity', label: 'Reading history', ok: true, ms: 310, state: 'end' },
  ]);
  L.applyEvent(m, 'delta', { seg: 0, text: 'The checks ' });
  L.applyEvent(m, 'delta', { seg: 0, text: 'are done.' });
  assert.equal(m.text, 'The checks are done.');
  const chip = { kind: 'settings', label: 'Concierge settings' };
  L.applyEvent(m, 'link', { id: 'L1', target: chip, label: chip.label });
  assert.equal(m.chips.L1.kind, 'settings');
  L.applyEvent(m, 'segment', { seg: 0, text: 'The checks [[L1]]', chips: { L1: chip } });
  assert.equal(m.text, 'The checks [[L1]]');
  L.applyEvent(m, 'highlight', { targets: [{ kind: 'agent', ref: 'box1/a' }] });
  assert.equal(m.highlights.length, 1);
  L.applyEvent(m, 'plan', { plan: { id: 'cp-0a1b2c3d4e', title: 'Run the checks' } });
  L.applyEvent(m, 'plan', { plan: { id: 'cp-0a1b2c3d4e', title: 'Run the tests' } });
  assert.equal(m.plans.length, 1);
  assert.equal(m.plans[0].title, 'Run the tests');
  L.applyEvent(m, 'plan-step', { i: 0 });
  L.applyEvent(m, 'bogus', {});
  L.applyEvent(m, 'done', { state: 'done', cost_usd: 0.072, ms: 6340, banner: null });
  assert.equal(m.state, 'done');
  assert.equal(L.activityLine(m), '1 step · 6.3 s · $0.07');
  L.applyEvent(m, 'error', { code: 'timeout', message: 'it took a nap' });
  assert.equal(m.error.code, 'timeout');
  L.applyEvent(m, 'snapshot', {
    turn: { id: 'ct-1', q: 'q', at: 'x', state: 'done', answer: 'Hello', chips: {} },
  });
  assert.equal(m.text, 'Hello');
});

test('fromTurn: a stored turn, tools without labels, the banner and the window', () => {
  const m = L.fromTurn({
    id: 'ct-2',
    q: 'who?',
    at: 'A',
    state: 'done',
    engine: 'offline',
    banner: 'Records only today',
    answer: 'Top: [[A:c1d2e3]]',
    window: { label: 'w' },
    chips: { 'A:c1d2e3': { kind: 'agent', label: 'c1d2e3' } },
    tools: [{ name: 'find', ms: 12, ok: true }],
    plans: ['cp-0a1b2c3d4e'],
    cost_usd: 0,
    ms: 1500,
  });
  assert.equal(m.banner, 'Records only today');
  assert.equal(m.window.label, 'w');
  assert.deepEqual(m.planIds, ['cp-0a1b2c3d4e']);
  assert.equal(m.tools[0].label, 'find');
  assert.equal(L.activityLine(m), '1 step · 1.5 s');
  assert.equal(L.activityLine({ tools: [], ms: null, cost_usd: null }), '');
  assert.deepEqual(L.segmentsOf(m), [{ seg: 0, text: 'Top: c1d2e3' }]);
});

test('the thread helpers: the day line, the text rule and the ask body', () => {
  assert.equal(
    L.todayLine({ turns: 17, usd: 1.234, plan_steps: 6, caps: { usd: 8 } }),
    'Today: 17 questions · $1.23 of $8 · 6 plan steps',
  );
  assert.equal(L.todayLine({ turns: 1, usd: 0, plan_steps: 0 }), 'Today: 1 question');
  assert.equal(L.todayLine(null), '');
  assert.equal(L.textOk('  hi '), 'hi');
  assert.equal(L.textOk('   '), null);
  assert.equal(L.textOk('x'.repeat(4001)), null);
  assert.equal(L.textOk(5), null);
  const at = { route: 'agents', agent: 'box1/claude-a' };
  assert.deepEqual(L.askCtx(at), { route: 'agents', agent: 'box1/claude-a' });
  assert.deepEqual(L.askCtx(at, true), { route: 'agents' }, 'the About chip was removed');
  assert.deepEqual(L.askCtx({ route: 'No Such!', section: 'Q q' }), {});
  assert.equal(L.askBody('  ', at, [], 'click'), null);
  assert.deepEqual(L.askBody(' who? ', { route: 'groups', noAbout: false }, [], 'key'), {
    text: 'who?',
    ctx: { route: 'groups' },
    via: 'key',
  });
  const refs = [{ kind: 'group', id: 'g-1' }];
  assert.deepEqual(L.askBody('q', { route: 'agents' }, refs, 'click').refs, refs);
});

test('a spoken question is sent as spoken only when it is exactly true', () => {
  const at = { route: 'agents' };
  assert.equal(L.askBody('what did I miss?', at, [], 'click', true).spoken, true);
  assert.equal('spoken' in L.askBody('what did I miss?', at, [], 'click', 'yes'), false);
  assert.equal(L.fromTurn({ id: 't1', q: 'x', spoken: true }).spoken, true);
});
