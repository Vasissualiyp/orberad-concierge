import test from 'node:test';
import assert from 'node:assert/strict';
import * as P from '../../src/orberad_concierge/static/planlogic.js';
import { needsLine } from '../../src/orberad_concierge/static/agentbar.js';

const row = (sid, state = 'working', extra = {}) => ({
  ref: 'box1/claude-' + sid,
  sid,
  host: 'box1',
  state,
  include: true,
  status: null,
  reason: null,
  result: null,
  preview: { line: 'x' },
  ...extra,
});
const plan = (o = {}) => ({
  id: 'cp-0a1b2c3d4e',
  rev: 1,
  digest: '0123456789abcdef',
  state: 'proposed',
  action: 'handoff',
  params: { kind: 'opencode', model: 'm', note: '', mark_old: 'done' },
  expires_at: '2030-01-01T15:00:00Z',
  rows: [row('c1d2e3'), row('c4d5e6', 'limited')],
  excluded: [],
  confirm: { label: 'Hand off 2 agents', danger: false, active_stops: 0, risks: [] },
  ...o,
});
const NOW = Date.parse('2030-01-01T14:50:00Z');

test('clock and secsLeft', () => {
  assert.equal(P.clock(872), '14:32');
  assert.equal(P.clock(-5), '0:00');
  assert.equal(P.clock(61.9), '1:01');
  assert.equal(P.secsLeft(plan(), NOW), 600);
  assert.equal(P.secsLeft(plan({ expires_at: null }), NOW), null);
});

test('view: a proposed plan can be confirmed once a row is ticked', () => {
  const v = P.view(plan(), NOW);
  assert.ok(v.open && v.canConfirm && v.canEdit);
  assert.equal(v.count, 2);
  assert.equal(v.label, 'Hand off 2 agents');
  assert.equal(v.editor, 'handoff');
  const none = plan({ rows: [row('a', 'working', { include: false })] });
  assert.equal(P.view(none, NOW).canConfirm, false);
  assert.equal(P.view(plan(), NOW, { busy: true }).canConfirm, false);
});

test('view: expiry by clock or by state disables confirm', () => {
  assert.equal(P.view(plan(), NOW + 700e3).expired, true);
  assert.equal(P.view(plan(), NOW + 700e3).canConfirm, false);
  assert.equal(P.view(plan({ state: 'expired' }), NOW).canConfirm, false);
  assert.equal(P.view(plan({ state: 'running' }), NOW).running, true);
  assert.equal(P.view(plan({ state: 'cancelled' }), NOW).cancelled, true);
});

test('risk gate: confirm needs the acknowledgement', () => {
  const p = plan({
    action: 'send',
    params: { text: 'push it with force' },
    confirm: { label: 'Send to 2 agents', risks: ['push', 'force'] },
  });
  assert.deepEqual(P.view(p, NOW).risks, ['push', 'force']);
  assert.equal(P.view(p, NOW).canConfirm, false);
  assert.equal(P.view(p, NOW, { ack: true }).canConfirm, true);
  assert.equal(P.view(p, NOW).editor, 'text');
  const body = { rev: 1, digest: p.digest, via: 'click', risk_ack: true };
  assert.deepEqual(P.confirmBody(p, 'click', true), body);
  assert.deepEqual(P.confirmBody(p, 'key', false), { rev: 1, digest: p.digest, via: 'key' });
  assert.equal(P.confirmBody(plan(), 'click', true).risk_ack, undefined, 'no risks: no risk_ack');
  assert.equal(P.confirmBody(plan(), 'weird', false).via, 'click');
});

test('kill plan: one red line, its own acknowledgement, no typed number', () => {
  const p = plan({
    action: 'kill',
    params: {},
    confirm: { label: 'Stop 2 agents', danger: true, active_stops: 1, risks: [] },
  });
  const v = P.view(p, NOW);
  assert.equal(v.stopsLine, 'Stops 2 agents (1 active)');
  assert.ok(v.needsAck);
  assert.equal(v.canConfirm, false);
  assert.equal(P.view(p, NOW, { ack: true }).canConfirm, true);
  assert.equal(P.confirmBody(p, 'click', true).risk_ack, true);
  p.rows[1].include = false;
  assert.equal(P.view(p, NOW).stopsLine, 'Stops 1 agent (1 active)');
  assert.equal(P.view(plan(), NOW).stopsLine, '');
  const tidy = plan({ action: 'cleanup', confirm: { danger: true, risks: [] } });
  assert.equal(P.view(tidy, NOW).stopsLine, 'Removes 2 ended agents');
});

test('the full texts are shown once each', () => {
  const same = { line: 'x', text: 'hello' };
  const p = plan({
    action: 'send',
    params: { text: 'hello' },
    rows: [row('a', 'working', { preview: same }), row('b', 'working', { preview: same })],
  });
  assert.deepEqual(P.view(p, NOW).texts, ['hello']);
  const none = plan({ action: 'send', params: { text: 'hi' }, rows: [] });
  assert.deepEqual(P.view(none, NOW).texts, ['hi']);
});

test('excluded list groups reasons', () => {
  assert.equal(P.excludedLine([]), '');
  assert.equal(
    P.excludedLine([
      { reason: 'waiting on a permission prompt: answer it yourself' },
      { reason: 'subagent' },
      { reason: 'waiting on a permission prompt: answer it yourself' },
    ]),
    '3 not included: 2 waiting on a permission prompt, 1 subagent',
  );
});

test('editBody sends only what changed', () => {
  const p = plan();
  const params = { kind: 'opencode', model: 'x', note: '', mark_old: 'done' };
  assert.deepEqual(P.editBody(p, { params }), { rev: 1, params: { model: 'x' } });
  assert.deepEqual(P.editBody(p, { params: { kind: 'opencode' } }), { rev: 1 });
  assert.deepEqual(P.editBody(p, { include: { a: false } }), { rev: 1, include: { a: false } });
  const s = plan({ action: 'send', params: { text: 'hi' } });
  assert.deepEqual(P.editBody(s, { text: 'hello' }), { rev: 1, text: 'hello' });
  assert.deepEqual(P.editBody(s, { text: 'hi' }), { rev: 1 });
  assert.deepEqual(P.editBody(p, { params: { mark_old: '' } }), {
    rev: 1,
    params: { mark_old: null },
  });
});

test('errorInfo maps the server codes', () => {
  const stale = P.errorInfo(409, 'stale', 'the plan changed meanwhile');
  assert.equal(stale.text, 'The plan changed meanwhile. Review it again or Re-plan.');
  assert.ok(stale.replan && stale.reload);
  assert.equal(P.errorInfo(409, 'stale', 'the plan expired; re-plan').text, stale.text);
  const running = P.errorInfo(409, 'stale', 'the plan is running');
  assert.equal(running.text, 'This plan was already running.');
  assert.ok(running.reload);
  assert.equal(P.errorInfo(409, 'confirm_required', 'x').kind, 'risk');
  assert.equal(P.errorInfo(400, 'bad_request', 'nothing is left to run').kind, 'empty');
  assert.equal(P.errorInfo(404, 'not_found', 'no such plan').kind, 'gone');
  assert.equal(P.errorInfo(0, 'network', '').kind, 'offline');
  assert.equal(P.errorInfo(429, 'rate_limited', 'slow down').kind, 'rate');
  assert.equal(
    P.errorInfo(429, 'rate_limited', 'daily limit reached: plan steps').text,
    'daily limit reached: plan steps',
  );
  assert.equal(P.errorInfo(403, 'forbidden', 'owner only').kind, 'owner');
  assert.equal(P.errorInfo(400, 'bad_request', 'weird').text, 'weird');
});

test('progress folds steps, replays are idempotent, result ends it', () => {
  const p = plan({ state: 'running' });
  const pr = P.newProgress(p);
  P.foldProgress(pr, 'plan-step', { i: 0, status: 'running' });
  assert.equal(P.rowStatus(pr, 0), 'running');
  assert.equal(P.rowStatus(pr, 1), 'queued');
  const made = { ref: 'box1/new', sid: 'fx1' };
  P.foldProgress(pr, 'plan-step', { i: 0, status: 'done', result: made });
  P.foldProgress(pr, 'plan-step', { i: 0, status: 'done', result: made });
  const why = 'it changed: was limited, now idle';
  P.foldProgress(pr, 'plan-step', { i: 1, status: 'skipped', reason: why });
  P.foldProgress(pr, 'plan-result', { state: 'partial', done: 1, skipped: 1, failed: 0 });
  assert.equal(pr.result.state, 'partial');
  assert.equal(pr.rows[0].result.sid, 'fx1');
  assert.equal(P.summaryLine(p, pr), `1 done · 1 skipped (${why})`);
  assert.deepEqual(P.onlySkipped(p, pr), {
    'box1/claude-c1d2e3': false,
    'box1/claude-c4d5e6': true,
  });
});

test('newProgress reads a stored finished plan; onlySkipped is null without skips', () => {
  const p = plan({
    state: 'done',
    result: { done: 2, skipped: 0, failed: 0 },
    rows: [
      row('a', 'working', { status: 'done' }),
      row('b', 'working', { status: 'failed', reason: 'the door was shut' }),
    ],
  });
  const pr = P.newProgress(p);
  assert.equal(pr.result.state, 'done');
  assert.equal(P.summaryLine(p, pr), '1 done · 1 failed (the door was shut)');
  assert.equal(P.onlySkipped(p, pr), null);
  const snap = P.foldProgress(P.newProgress(plan()), 'snapshot', { plan: p });
  assert.equal(snap.result.state, 'done');
  assert.equal(P.summaryLine(plan(), P.newProgress(plan())), 'Nothing ran');
});

test('the action line of each kind of plan', () => {
  const line = (action, params) => P.actionLine(plan({ action, params }));
  assert.equal(line('mark', { state: 'done' }), '→ done');
  assert.equal(line('mark', { state: null }), '→ mark removed');
  assert.equal(line('move', { group_name: 'docs' }), '→ group docs');
  assert.equal(line('handoff', { kind: 'claude', model: 'x' }), '→ claude · model x');
  assert.equal(line('handoff', {}), '→ same program · default model');
  assert.equal(
    line('spawn', { kind: 'claude', cwd: '~/demo-project', group_name: 'docs' }),
    '→ claude · default model · ~/demo-project · group docs',
  );
  assert.equal(line('send', {}), '');
});

test('the promoted agent that waits for the person', () => {
  assert.equal(needsLine({ state: 'needs_permission' }), 'The agent is asking for a permission');
  assert.equal(needsLine({ state: 'working' }), null);
  assert.equal(needsLine(undefined), null);
});

test('an unknown step is said in the final line and offers a new plan', () => {
  const plan = { rows: [row('a'), row('b')] };
  const pr = {
    rows: {
      0: { status: 'unknown', reason: 'the server stopped, check it' },
      1: { status: 'skipped', reason: 'not run' },
    },
  };
  assert.equal(P.unsure(pr), true);
  assert.match(P.summaryLine(plan, pr), /1 unknown \(the server stopped, check it\)/);
  assert.equal(P.unsure({ rows: { 0: { status: 'done' } } }), false);
});
