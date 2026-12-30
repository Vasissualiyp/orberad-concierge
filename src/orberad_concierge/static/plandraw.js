// What a plan card looks like, drawn from the card's state (plan.js). All text goes in as text
// nodes.

import * as P from './planlogic.js';
import { button, el, viaOf } from './thread.js';

const KINDS = ['', 'claude', 'codex', 'opencode'];

/** "Open in Quick chat": what the `quickchat` service offers, or null. */
function quickchatOpen(sdk, text) {
  const quickchat = sdk.services.get('quickchat', '>=1,<2');
  return quickchat?.open ? () => quickchat.open({ text }) : null;
}

/** A button of the card; `key` keeps the focus on it across a redraw. */
function act(card, key, label, run, cls = 'btn') {
  const b = button(cls, label, run);
  b.dataset.f = key;
  return b;
}

function box(card, key, checked, label, change) {
  const input = el('input');
  input.type = 'checkbox';
  input.checked = checked;
  input.dataset.f = key;
  input.addEventListener('change', () => change(input.checked));
  return el('label', 'cc-pack', input, el('span', '', label));
}

function head(card, v) {
  const title = el('h4', 'cc-pt', card.plan.title || 'Plan');
  title.id = card.id + 't';
  const meta = el('span', 'cc-pmeta');
  if (v.open && v.left != null) meta.append(el('span', 'cc-pexp', 'expires in ' + P.clock(v.left)));
  if (v.expired) meta.append(el('span', 'cc-pexp', 'expired'));
  if (v.canEdit && v.editor) {
    const toggle = act(
      card,
      'edit',
      card.editing ? 'Close editor' : 'Edit',
      () => {
        card.editing = !card.editing;
        card.paint();
      },
      'btn quiet cc-pedit-open',
    );
    toggle.setAttribute('aria-expanded', String(card.editing));
    meta.append(toggle);
  }
  return el('div', 'cc-ph', title, meta);
}

/** The text the agents would get, its risk flags and the acknowledgement. */
function review(card, v) {
  const flags = v.risks;
  const name = flags.length
    ? 'Review this text'
    : card.plan.action === 'send'
      ? 'Message'
      : 'Text for the agent';
  const out = el('div', 'cc-ptext' + (flags.length ? ' risk' : ''), el('div', 'cc-pth', name));
  out.append(...v.texts.map((t) => el('pre', '', t)));
  if (flags.length) {
    const words = flags.map((f) => P.RISK_TEXT[f] || f).join(', ');
    out.append(el('div', 'cc-pflags', `It mentions: ${words}`));
  }
  return out;
}

function field(label, control) {
  return el('label', 'field', el('span', 'cc-plabel', label), control);
}

function input(card, tag, name, value, attrs = {}) {
  const node = el(tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  node.value = card.drafts[name] ?? value ?? '';
  node.dataset.f = 'e-' + name;
  node.addEventListener('input', () => (card.drafts[name] = node.value));
  return node;
}

function choice(card, name, value, options) {
  const node = el(
    'select',
    'cc-select',
    ...options.map(([v, label]) => {
      const option = el('option', '', label);
      option.value = v;
      return option;
    }),
  );
  node.value = card.drafts[name] ?? value ?? '';
  node.dataset.f = 'e-' + name;
  node.addEventListener('change', () => (card.drafts[name] = node.value));
  return node;
}

function editor(card) {
  const { action, params: q = {} } = card.plan;
  const d = card.drafts;
  const close = () => {
    card.editing = false;
    card.drafts = {};
    card.paint();
    card.el.querySelector('[data-f="edit"]')?.focus();
  };
  const fields = [];
  if (action === 'send') {
    const text = input(card, 'textarea', 'text', q.text, { rows: '4', maxlength: '4000' });
    fields.push(field('Message', text));
  } else {
    fields.push(
      field(
        'Hand off to',
        choice(
          card,
          'kind',
          q.kind,
          KINDS.map((k) => [k, k || 'same program']),
        ),
      ),
      field('Model', input(card, 'input', 'model', q.model, { type: 'text' })),
      field(
        'Note for the new agent',
        input(card, 'textarea', 'note', q.note, { rows: '3', maxlength: '2000' }),
      ),
      field(
        'Old agent after',
        choice(card, 'mark_old', q.mark_old, [
          ['', 'unchanged'],
          ['done', 'mark done'],
          ['idle', 'mark idle'],
        ]),
      ),
    );
  }
  const save = (e) => {
    const change =
      action === 'send'
        ? { text: d.text ?? q.text }
        : {
            params: {
              kind: d.kind ?? q.kind,
              model: d.model ?? q.model,
              note: d.note ?? q.note,
              mark_old: d.mark_old ?? q.mark_old,
            },
          };
    card.editing = false;
    card.edit(change, viaOf(e));
  };
  const out = el(
    'div',
    'cc-peditor',
    ...fields,
    el(
      'div',
      'cc-pfoot',
      act(card, 'save', 'Save changes', save),
      act(card, 'discard', 'Discard', close, 'btn quiet'),
    ),
  );
  out.setAttribute('role', 'group');
  out.setAttribute('aria-label', 'Edit the plan');
  out.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    e.preventDefault();
    e.stopPropagation();
    close();
  });
  return out;
}

function rowStatus(card, v, r, i) {
  const pr = card.progress;
  if (!r.include || !(v.running || v.final || pr.result)) return null;
  const st = P.rowStatus(pr, i);
  const s = pr.rows[i] || {};
  const words = {
    queued: 'waiting',
    running: 'running',
    done: '✓ done',
    skipped: 'skipped',
    failed: '✗ failed',
    unknown: '? unknown',
  };
  const status = el('span', 'cc-pst ' + st, words[st] || st);
  status.dataset.status = st;
  if (st === 'running') {
    const spin = el('i', 'cc-spin');
    spin.setAttribute('aria-hidden', 'true');
    status.prepend(spin);
  }
  if (s.reason) status.append(': ' + s.reason);
  const made = s.result?.ref && s.result.ref !== r.ref ? card.deps.chip(s.result.ref) : null;
  return el('div', 'cc-pr3', status, made);
}

function row(card, v, r, i) {
  const tick = el('input');
  tick.type = 'checkbox';
  tick.checked = r.include;
  tick.disabled = !v.canEdit;
  tick.dataset.f = 'inc:' + r.ref;
  const said = [r.name, r.sid, r.title].filter(Boolean).join(', ');
  tick.setAttribute('aria-label', 'Include ' + (r.ref === 'new' ? 'the new agent' : said));
  tick.addEventListener('change', () => card.edit({ include: { [r.ref]: tick.checked } }, 'click'));
  // the name and title are the record's, as they were when the plan was made
  const who =
    r.ref === 'new' ? el('span', 'cc-pnew', 'new agent') : card.deps.chip(r.ref, r.name || r.sid);
  const title = r.title && r.title !== r.name ? el('div', 'cc-ptitle', r.title) : null;
  if (title) title.title = `${r.sid}: ${r.title}`;
  const line = [
    el('label', 'cc-ptick', tick),
    who,
    el('span', 'cc-pplace', r.place || r.host || ''),
    el('span', 'cc-pstate ' + r.state, P.stateWord(r.state)),
  ];
  const item = el(
    'li',
    'cc-prow' + (r.include ? '' : ' off'),
    el('div', 'cc-pr1', ...line),
    title,
    r.preview?.line && r.preview.line !== r.preview.text
      ? el('div', 'cc-pline', r.preview.line)
      : null,
    rowStatus(card, v, r, i),
  );
  item.dataset.row = r.ref;
  return item;
}

function rows(card, v) {
  const list = el('ul', 'cc-prows', ...(card.plan.rows || []).map((r, i) => row(card, v, r, i)));
  list.setAttribute('aria-label', 'Agents in this plan');
  if (!(v.final || v.cancelled)) return list;
  const summary = v.cancelled ? 'Cancelled' : P.summaryLine(card.plan, card.progress);
  const out = el('details', 'cc-pdet ' + card.plan.state, el('summary', '', summary), list);
  out.open = card.open;
  out.addEventListener('toggle', () => (card.open = out.open));
  return out;
}

function excluded(card, v) {
  if (!v.excludedLine) return null;
  const items = card.plan.excluded.map((e) => el('li', '', `${e.sid || e.ref}: ${e.reason}`));
  return el('details', 'cc-pex', el('summary', '', v.excludedLine), el('ul', '', ...items));
}

function caps(card, v) {
  const c = card.plan.caps;
  if (!c || !v.open) return null;
  const starts = ['spawn', 'handoff'].includes(card.plan.action)
    ? ` · ${c.starts_left_today} starts left`
    : '';
  return el('div', 'cc-pcaps', `${c.steps_left_today} steps left today${starts}`);
}

function footer(card, v) {
  const out = [];
  const again = (e) => card.replan(false, viaOf(e));
  if (v.open) {
    const go = act(card, 'go', v.label, (e) => card.confirm(viaOf(e)), 'btn primary cc-pgo');
    if (v.danger) go.className = 'btn danger cc-pgo';
    go.disabled = !v.canConfirm;
    out.push(
      go,
      act(card, 'cancel', 'Cancel', (e) => card.cancel(viaOf(e))),
      act(card, 'replan', 'Re-plan', again),
    );
    if (card.plan.action === 'spawn') {
      const open = quickchatOpen(card.sdk, card.plan.params.prompt);
      if (open) out.push(act(card, 'quick', 'Open in Quick chat', open, 'btn quiet'));
    }
  } else if (v.running) {
    out.push(act(card, 'cancel', 'Cancel', (e) => card.cancel(viaOf(e))));
  } else if (v.expired || card.msg?.replan) {
    out.push(act(card, 'replan', 'Re-plan', again, 'btn primary'));
  } else if (v.final && P.onlySkipped(card.plan, card.progress)) {
    out.push(act(card, 'replan', 'Re-plan skipped', (e) => card.replan(true, viaOf(e)), 'btn'));
  } else if (v.final && P.unsure(card.progress)) {
    out.push(act(card, 'replan', 'Re-plan', again, 'btn'));
  }
  for (const b of out) if (card.busy) b.disabled = true;
  return out.length ? el('div', 'cc-pfoot cc-pacts', ...out) : null;
}

export function drawPlan(card) {
  const { plan, el: host } = card;
  const v = card.view();
  const at = document.activeElement;
  if (at !== host) card.focused = host.contains(at) ? at.dataset.f : null;
  host.className =
    'cc-plan' + (v.danger ? ' danger' : '') + (v.cancelled || v.expired ? ' off' : '');
  host.setAttribute('role', 'group');
  host.setAttribute('aria-labelledby', card.id + 't');
  host.dataset.state = plan.state;
  host.dataset.rev = plan.rev;

  const line = P.actionLine(plan);
  const parts = [head(card, v), line ? el('div', 'cc-pa', line) : null];
  if (plan.why) parts.push(el('div', 'cc-pwhy', plan.why));
  parts.push(...(plan.warnings || []).map((w) => el('div', 'cc-pw', w)));
  if (v.stopsLine && !v.final) parts.push(el('div', 'cc-pstop', v.stopsLine));
  if (v.texts.length && !v.final) parts.push(review(card, v));
  if (card.editing && v.canEdit) parts.push(editor(card));
  parts.push(rows(card, v), excluded(card, v), caps(card, v));
  if (v.needsAck) {
    const label = v.risks.length ? 'I have read this text' : 'I understand';
    parts.push(
      box(card, 'ack', card.ack, label, (on) => {
        card.ack = on;
        card.paint();
      }),
    );
  }
  if (v.running && !card.progress.result) {
    const done = Object.values(card.progress.rows).filter((r) => r.status !== 'running').length;
    parts.push(el('div', 'cc-psum', `Running… ${done} of ${v.count}`));
  }
  if (card.msg) {
    const msg = el('div', 'cc-err', card.msg.text);
    msg.setAttribute('role', 'alert');
    parts.push(msg);
  }
  parts.push(footer(card, v));
  host.replaceChildren(...parts.filter(Boolean));
  if (card.focused) {
    const again = host.querySelector(`[data-f="${CSS.escape(card.focused)}"]`);
    // while its button is off or gone the card holds the focus: the place in the page is not lost
    host.tabIndex = -1;
    (again && !again.disabled ? again : host).focus({ preventScroll: true });
  }
}
