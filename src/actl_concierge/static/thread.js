// One turn as the view draws it: the question, the window it named, the steps, the answer as
// small markdown with chips, plan cards, the error or "Stopped." with Retry, and what other
// plugins add under a finished turn. All text goes in as text nodes.

import { agentName, chipButton, tokenize } from './chips.js';
import { miniMd } from './md.js';
import { BASE, newest } from './shared.js';
import { activityLine, stepTime, windowLabel } from './turnlogic.js';

export function el(tag, cls, ...kids) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  node.append(...kids.filter((k) => k !== null && k !== undefined));
  return node;
}

export function button(cls, label, run, attrs = {}) {
  const b = el('button', cls);
  b.type = 'button';
  if (label) b.textContent = label;
  for (const [name, value] of Object.entries(attrs)) b.setAttribute(name, value);
  b.addEventListener('click', run);
  return b;
}

/** `click` or `key`, as the button was pressed. */
export const viaOf = (event) => (event.detail === 0 ? 'key' : 'click');

/** Chips and text; a comma or full stop after a chip never starts a line of its own. */
function pieces(tokens, deps) {
  const out = [];
  let chip = null;
  for (const t of tokens) {
    if (t.t === 'chip') {
      chip = chipButton(t.id, t.chip, deps);
      out.push(chip);
      continue;
    }
    const [mark] = (chip && /^[,.;:!?)\]]+/.exec(t.v)) || [''];
    if (mark) out.splice(-1, 1, el('span', 'cc-keep', chip, mark));
    if (t.v.length > mark.length) out.push(document.createTextNode(t.v.slice(mark.length)));
    chip = null;
  }
  return out;
}

function runs(inl, m, deps) {
  return inl.flatMap((r) => {
    const inner = pieces(tokenize(r.v, m.chips), deps);
    if (r.k === 't') return inner;
    return [el(r.k === 'b' ? 'strong' : 'code', '', ...inner)];
  });
}

/** The answer's markdown as elements. */
function renderBlocks(blocks, m, deps) {
  return blocks.map((b) => {
    if (b.t === 'p') return el('p', '', ...runs(b.inl, m, deps));
    if (b.t === 'h') return el('h4', '', ...runs(b.inl, m, deps));
    if (b.t === 'pre') return el('pre', '', el('code', '', b.text));
    return el(b.t, '', ...b.items.map((it) => el('li', '', ...runs(it, m, deps))));
  });
}

function paintSteps(details, m) {
  const running = m.state === 'running';
  details.hidden = !m.tools.length && !running;
  if (details.hidden) return;
  const now = m.tools.findLast((t) => t.state === 'start');
  const line = running ? (now ? now.label + '…' : 'Working…') : activityLine(m);
  const rows = m.tools.map((t) => {
    const state = t.state === 'start' ? 'run' : t.ok === false ? 'no' : 'ok';
    const mark = el('span', state, { run: '… ', no: '✗ ', ok: '✓ ' }[state]);
    const time = state !== 'run' && t.ms != null ? ` · ${stepTime(t.ms)}` : '';
    return el('li', '', mark, (t.label || t.name) + time);
  });
  const summary = el('summary', '', line);
  details.classList.toggle('bare', !rows.length); // nothing to unfold yet
  details.replaceChildren(summary, el('ul', '', ...rows));
}

function plans(box, deps) {
  const held = new Map();
  /** `stored`: the name a plan's row holds; without it, what the fleet calls the agent now. */
  function planChip(ref, stored) {
    const card = deps.env().cards.get(ref);
    const sid = card ? card.sid : ref.split('/').pop();
    const label = stored || agentName(card, sid);
    const exact = !!stored; // the row's title stands beside it
    return chipButton('A:' + sid, { kind: 'agent', ref, sid, label, exact }, deps);
  }
  async function mount(entry, plan) {
    // an earlier conversation only says that there was one
    if (deps.readOnly) return void (entry.el.textContent = 'A plan was proposed here.');
    try {
      const { mountPlan } = await import('./plan.js');
      if (entry.gone) return;
      entry.handle = mountPlan(entry.el, entry.plan || plan, {
        sdk: deps.sdk,
        chip: planChip,
        onChange: (next) => (entry.plan = next),
      });
    } catch {
      entry.el.textContent = 'Plan: ' + (plan.title || '');
    }
  }
  async function fetchPlan(entry, id) {
    try {
      const plan = await deps.sdk.api.get(`${BASE}/plans/${id}`);
      entry.plan = plan;
      if (!entry.gone) await mount(entry, plan);
    } catch {
      entry.el.textContent = 'This plan is gone.';
    }
  }
  return {
    /** `m`: the turn as it is now; a turn that is followed gets a new model. */
    paint(m) {
      const wanted = m.plans.length ? m.plans : m.planIds.map((id) => ({ id, stub: true }));
      for (const plan of wanted) {
        let entry = held.get(plan.id);
        if (!entry) {
          entry = { el: el('section', 'cc-plan'), handle: null, plan: null };
          entry.el.dataset.plan = plan.id;
          held.set(plan.id, entry);
          box.append(entry.el);
          if (plan.stub && !deps.readOnly) void fetchPlan(entry, plan.id);
          else {
            entry.plan = plan;
            void mount(entry, plan);
          }
        } else if (!plan.stub && plan.rev > (entry.plan?.rev ?? Infinity)) {
          entry.plan = plan;
          entry.handle?.update(plan);
        }
      }
    },
    openConfirm: () => newest(held.values(), (e) => e.handle?.openConfirm()),
    destroy() {
      for (const entry of held.values()) {
        entry.gone = true;
        entry.handle?.destroy();
      }
      held.clear();
    },
  };
}

function turnActions(box, deps) {
  const held = new Map();
  const items = () =>
    [...deps.sdk.points.items('concierge.turn_actions')].sort(
      (a, b) => (a.order ?? 100) - (b.order ?? 100),
    );
  return {
    paint(m) {
      if (m.state === 'running' || !deps.thread) return;
      for (const item of items()) {
        try {
          if (held.has(item.id)) held.get(item.id).update?.(m);
          else if (item.applies(m)) {
            const host = el('span', 'cc-action');
            box.append(host);
            const ctx = { sdk: deps.sdk, turn: m, thread: deps.thread(), phone: deps.phone() };
            held.set(item.id, item.mount(host, ctx) || {});
          }
        } catch (error) {
          console.warn(`turn action ${item.id} failed`, error);
        }
      }
    },
    destroy() {
      for (const view of held.values()) view.destroy?.();
      held.clear();
    },
  };
}

/**
 * @param {object} model a turn of turnlogic @param {object} deps {sdk, env, open, menu, phone,
 *   thread?, retry?(id, via)}: without `retry` and `thread` (a read-only archive) there are none
 * @returns {{el: HTMLElement, paint(model?: object): void, openConfirm(): object|null, destroy(): void}}
 */
export function drawTurn(model, deps) {
  let m = model;
  const q = el('div', 'cc-q', m.q);
  const win = el('div', 'cc-win');
  const steps = el('details', 'cc-acts');
  const banner = el('div', 'cc-banner');
  const text = el('div', 'cc-seg');
  const planBox = el('div', 'cc-plans');
  const error = el('div', 'cc-err');
  error.setAttribute('role', 'alert');
  const stopped = el('div', 'cc-stopped', 'Stopped.');
  const retry = button('btn cc-retry', 'Retry', (e) => deps.retry(m.id, viaOf(e)));
  const actions = el('div', 'cc-actions');
  const answer = el('div', 'cc-a', steps, banner, text, planBox, error, stopped, retry, actions);
  const root = el('article', 'cc-turn', q, win, answer);
  root.dataset.id = m.id;
  const cards = plans(planBox, deps);
  const extra = turnActions(actions, deps);
  let shown = null;

  function paint(next = m) {
    m = next;
    const running = m.state === 'running';
    const label = windowLabel(m.window, Intl.DateTimeFormat().resolvedOptions().timeZone);
    win.hidden = !label;
    win.textContent = label;
    paintSteps(steps, m);
    banner.hidden = !m.banner;
    banner.textContent = m.banner || '';
    const key = JSON.stringify([m.text, m.chips, running, deps.envKey()]);
    if (key !== shown) {
      shown = key;
      text.replaceChildren(...renderBlocks(miniMd(m.text), m, deps));
      if (running) {
        const cursor = el('i', 'cc-cursor');
        cursor.setAttribute('aria-hidden', 'true');
        (text.lastElementChild || text).append(cursor);
      }
    }
    cards.paint(m);
    error.hidden = !m.error;
    error.textContent = m.error ? m.error.message || 'The concierge could not answer.' : '';
    stopped.hidden = m.state !== 'stopped';
    retry.hidden = !deps.retry || (m.state !== 'failed' && m.state !== 'stopped');
    root.classList.toggle('running', running);
    extra.paint(m);
  }
  paint();
  return {
    el: root,
    paint,
    openConfirm: cards.openConfirm,
    destroy() {
      cards.destroy();
      extra.destroy();
    },
  };
}
