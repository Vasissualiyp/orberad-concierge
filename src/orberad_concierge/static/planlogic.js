// The pure rules of the plan card: what it shows and which buttons work, the risk gate, the
// bodies of its requests, the folding of the progress events and the error texts. No DOM, no
// imports.

export const RISK_TEXT = {
  push: 'push',
  force: 'force',
  merge: 'merge',
  rebase: 'rebase',
  'reset --hard': 'reset --hard',
  'rm -rf': 'rm -rf',
  delete: 'delete',
  drop: 'drop',
  credentials: 'credentials',
  sudo: 'sudo',
  url: 'a URL',
};
const WORD = {
  needs_permission: 'needs permission',
  waiting_input: 'waiting for you',
  working: 'working',
  background: 'background work',
  limited: 'limited',
  done: 'done',
  idle: 'idle',
  error: 'error',
  dead: 'ended',
  new: 'new',
};
export const stateWord = (s) => WORD[s] || String(s || 'unknown');
const FINAL = new Set(['done', 'partial', 'failed']);
export const isFinal = (p) => !!p && FINAL.has(p.state);

/** "14:32" from a number of seconds (never negative). */
export const clock = (secs) => {
  const s = Math.max(0, Math.floor(secs));
  return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
};
/** Seconds left of a plan's quarter of an hour; null when it has no expiry. */
export const secsLeft = (plan, now) => {
  const t = Date.parse(plan && plan.expires_at);
  return Number.isFinite(t) ? Math.max(0, (t - now) / 1000) : null;
};

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

function stops(plan, count) {
  if (plan.action === 'kill') {
    const active = (plan.confirm || {}).active_stops;
    return `Stops ${plural(count, 'agent')}` + (active ? ` (${active} active)` : '');
  }
  return plan.action === 'cleanup' ? `Removes ${plural(count, 'ended agent')}` : '';
}

/** The full texts an agent would receive, each once. */
function texts(plan) {
  const out = new Set();
  for (const r of plan.rows || [])
    if (r.include && r.preview && r.preview.text) out.add(r.preview.text);
  if (!out.size && plan.action === 'send' && plan.params?.text) out.add(plan.params.text);
  return [...out];
}

/** The card as data: what is shown and which buttons work. `ack` = the acknowledgement box,
 * `busy` = a request is out. */
export function view(plan, now, { ack = false, busy = false } = {}) {
  const count = (plan.rows || []).filter((r) => r.include).length;
  const c = plan.confirm || {};
  const left = secsLeft(plan, now);
  const expired = plan.state === 'expired' || (plan.state === 'proposed' && left === 0);
  const open = plan.state === 'proposed' && !expired;
  const risks = open ? c.risks || [] : [];
  const danger = !!c.danger;
  const needsAck = open && (danger || risks.length > 0);
  return {
    open,
    expired,
    running: plan.state === 'running',
    cancelled: plan.state === 'cancelled',
    final: isFinal(plan),
    left,
    count,
    risks,
    needsAck,
    danger,
    stopsLine: danger && count ? stops(plan, count) : '',
    label: c.label || 'Confirm',
    canConfirm: open && !busy && count > 0 && (!needsAck || ack),
    canEdit: open && !busy,
    editor: plan.action === 'send' ? 'text' : plan.action === 'handoff' ? 'handoff' : null,
    texts: texts(plan),
    excludedLine: excludedLine(plan.excluded || []),
  };
}

/** "2 not included: 1 waiting on a permission prompt, 1 subagent" from the excluded list's
 * reasons. */
export function excludedLine(ex) {
  if (!ex.length) return '';
  const n = new Map();
  for (const e of ex) {
    const k = String(e.reason || 'excluded').replace(/:.*$/, '');
    n.set(k, (n.get(k) || 0) + 1);
  }
  return `${ex.length} not included: ` + [...n].map(([k, v]) => `${v} ${k}`).join(', ');
}

/** The body of POST .../confirm: the plan exactly as shown; `risk_ack` only when the plan asks
 * for the acknowledgement and the box is ticked. */
export function confirmBody(plan, via, ack) {
  const c = plan.confirm || {};
  const asked = c.danger || (c.risks || []).length > 0;
  return {
    rev: plan.rev,
    digest: plan.digest,
    via: via === 'key' ? 'key' : 'click',
    ...(ack && asked ? { risk_ack: true } : {}),
  };
}

/** The body of POST .../edit from the editors' fields; only what changed. */
export function editBody(plan, { text, params, include } = {}) {
  const b = { rev: plan.rev };
  if (include) b.include = include;
  if (text != null && plan.action === 'send' && text !== (plan.params || {}).text) b.text = text;
  if (params && plan.action === 'handoff') {
    const p = {};
    for (const k of ['kind', 'model', 'note', 'mark_old'])
      if (k in params && (params[k] || null) !== ((plan.params || {})[k] || null))
        p[k] = params[k] || null;
    if (Object.keys(p).length) b.params = p;
  }
  return b;
}

const CHANGED = 'The plan changed meanwhile. Review it again or Re-plan.';

/** An error of the plan routes -> {kind, text, replan?, reload?}, said plainly. */
export function errorInfo(status, code, message) {
  const m = String(message || '');
  if (status === 0) return { kind: 'offline', text: 'You are offline: nothing was sent.' };
  if (code === 'stale') {
    const state = /^the plan is (\w+)/.exec(m);
    if (state) return { kind: 'state', text: `This plan was already ${state[1]}.`, reload: true };
    return { kind: 'stale', text: CHANGED, replan: true, reload: true };
  }
  if (code === 'confirm_required') return { kind: 'risk', text: 'Tick the acknowledgement first.' };
  if (/^nothing is left/.test(m))
    return { kind: 'empty', text: 'Nothing would run: keep at least one agent ticked.' };
  if (status === 404) return { kind: 'gone', text: 'This plan is gone.' };
  if (status === 429 && /^daily limit/.test(m)) return { kind: 'cap', text: m };
  if (status === 429) return { kind: 'rate', text: 'Too many confirmations: wait a minute.' };
  if (status === 403) return { kind: 'owner', text: 'Only the owner can run plans.' };
  return { kind: 'other', text: m || 'The plan request failed.' };
}

/** Progress of a run: `plan-step` events by row index; replays (same index again) just
 * overwrite. `plan-result` ends it. */
export const newProgress = (plan) => {
  const rows = {};
  (plan.rows || []).forEach((r, i) => {
    if (r.include && r.status)
      rows[i] = { status: r.status, reason: r.reason || null, result: r.result || null };
  });
  return { rows, result: isFinal(plan) ? { state: plan.state, ...(plan.result || {}) } : null };
};
export function foldProgress(pr, type, d) {
  if (type === 'plan-step' && Number.isInteger(d.i))
    pr.rows[d.i] = { status: d.status, reason: d.reason || null, result: d.result || null };
  else if (type === 'plan-result')
    pr.result = {
      state: d.state,
      done: d.done || 0,
      skipped: d.skipped || 0,
      failed: d.failed || 0,
    };
  else if (type === 'snapshot' && d.plan) Object.assign(pr, newProgress(d.plan));
  return pr;
}
/** The row's status for display: queued (included, nothing yet) | running | done | skipped |
 * failed | unknown. */
export const rowStatus = (pr, i) => (pr.rows[i] || { status: 'queued' }).status;

/** "4 done · 1 skipped (it changed: was working, now done) · 1 failed (…)": the final line, with
 * each reason once. */
export function summaryLine(plan, pr) {
  const rows = (plan.rows || [])
    .map((r, i) => ({ r, s: pr.rows[i] }))
    .filter((x) => x.r.include && x.s);
  const n = (st) => rows.filter((x) => x.s.status === st);
  const why = (st) => [
    ...new Set(
      n(st)
        .map((x) => x.s.reason)
        .filter(Boolean),
    ),
  ];
  const out = [];
  if (n('done').length) out.push(`${n('done').length} done`);
  for (const st of ['unknown', 'skipped', 'failed'])
    if (n(st).length)
      out.push(
        `${n(st).length} ${st}` + (why(st).length ? ` (${why(st).slice(0, 2).join('; ')})` : ''),
      );
  return out.join(' · ') || 'Nothing ran';
}
/** Whether a step's outcome is not known (the server stopped during it). */
export const unsure = (pr) => Object.values(pr.rows).some((r) => r.status === 'unknown');

/** "Re-plan skipped": a fresh plan has every row that did not run; this is the `include` map for
 * the edit that follows (false for each ref that did not end skipped). */
export function onlySkipped(plan, pr) {
  const keep = new Set(
    (plan.rows || [])
      .filter((r, i) => r.include && pr.rows[i] && pr.rows[i].status === 'skipped')
      .map((r) => r.ref),
  );
  const inc = {};
  for (const r of plan.rows || []) inc[r.ref] = keep.has(r.ref);
  return keep.size ? inc : null;
}

/** The action line under the title: "→ done", "→ group docs", "→ claude · model X". */
export function actionLine(plan) {
  const q = plan.params || {};
  switch (plan.action) {
    case 'mark':
      return q.state ? `→ ${q.state}` : '→ mark removed';
    case 'move':
      return `→ group ${q.group_name || q.group || ''}`;
    case 'handoff':
      return (
        `→ ${q.kind || 'same program'} · ${q.model ? 'model ' + q.model : 'default model'}` +
        (q.mark_old ? ` · mark the old one ${q.mark_old}` : '')
      );
    case 'spawn':
      return (
        `→ ${q.kind || 'claude'} · ${q.model ? 'model ' + q.model : 'default model'} · ${q.cwd}` +
        (q.host ? ` on ${q.host}` : '') +
        (q.group_name ? ` · group ${q.group_name}` : '')
      );
    default:
      return '';
  }
}
