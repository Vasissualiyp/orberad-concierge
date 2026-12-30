// The plan card of an answer: its state, the requests (edit, re-plan, cancel, the one confirm)
// and the stream of a run. What it looks like is in plandraw.js, its rules in planlogic.js.

import { drawPlan } from './plandraw.js';
import * as P from './planlogic.js';
import { BASE } from './shared.js';

let seq = 0;

class Card {
  constructor(el, plan, deps) {
    Object.assign(this, {
      el,
      plan,
      deps,
      sdk: deps.sdk,
      id: 'ccp' + ++seq,
      ack: false,
      busy: false,
      editing: false,
      drafts: {},
      msg: null,
      es: null,
      live: false,
      gone: false,
      open: !P.isFinal(plan),
      progress: P.newProgress(plan),
    });
    this.off = this.sdk.events.on('x.concierge.changed', (event) => this.changed(event));
    this.paint();
    if (plan.state === 'running') this.connect();
  }

  view() {
    return P.view(this.plan, Date.now(), { ack: this.ack, busy: this.busy });
  }

  path(rest = '') {
    return `${BASE}/plans/${this.plan.id}${rest}`;
  }

  /** A plan as the server holds it now: a new revision has to be read and acknowledged again. */
  adopt(plan) {
    if (plan.rev !== this.plan.rev) {
      this.ack = false;
      this.editing = false;
      this.drafts = {};
    }
    this.plan = plan;
    this.progress = P.newProgress(plan);
    this.deps.onChange?.(plan);
    if (plan.state === 'running') this.connect();
  }

  async reload() {
    try {
      const plan = await this.sdk.api.get(this.path());
      if (!this.gone) this.adopt(plan);
    } catch {
      // shown as it is
    }
  }

  /** Another page ran or dropped this plan. An open plan is never replaced under the person's
   * eyes: its confirm is refused as stale and says so. */
  async changed(event) {
    if (event?.what !== 'plan' || event.id !== this.plan.id || this.es || this.busy) return;
    // an ended plan stays as it is (a late `running` of a quick run must not redraw it)
    const ended = P.isFinal(this.plan) || this.plan.state === 'cancelled';
    if (ended || event.state === 'proposed' || event.state === this.plan.state) return;
    await this.reload();
    if (!this.gone) this.paint();
  }

  // ---- requests: each carries the rev; a refusal reloads the plan where it changed ----------
  async call(rest, body, via, then) {
    this.busy = true;
    this.msg = null;
    this.paint();
    try {
      const answer = await this.sdk.api.post(this.path(rest), body, { via });
      this.busy = false;
      if (!this.gone) await then(answer);
    } catch (error) {
      this.busy = false;
      const info = P.errorInfo(error.status, error.code, error.message);
      if (info.reload) await this.reload();
      this.msg = { text: info.text, replan: info.replan };
    }
    if (!this.gone) this.paint();
  }

  confirm(via) {
    if (!this.view().canConfirm) return;
    this.run(P.confirmBody(this.plan, via, this.ack));
  }

  run(body) {
    void this.call('/confirm', body, body.via, (answer) => {
      this.editing = false;
      this.live = true;
      this.plan = { ...this.plan, state: 'running' };
      this.progress = P.newProgress(this.plan);
      this.connect(answer.stream);
    });
  }

  /** A sheet asks, and only its OK confirms what was shown. Says what it asks about, or null when
   * the card's own button would not work. */
  openConfirm() {
    const v = this.view();
    if (!v.canConfirm) return null;
    const body = P.confirmBody(this.plan, 'click', this.ack);
    const agents = `${v.count} agent${v.count === 1 ? '' : 's'}`;
    // what it does, to which ones and with which text: a person confirms what they see
    const named = (this.plan.rows || [])
      .filter((r) => r.include && r.ref !== 'new')
      .map((r) => [r.name || r.title, r.sid].filter(Boolean).join(' '));
    void this.sdk.ui
      .confirm({
        title: this.plan.title,
        body: [`${v.label}. ${agents}.`, P.actionLine(this.plan), named.join('; '), ...v.texts]
          .filter(Boolean)
          .join(' '),
        confirmLabel: v.label,
        danger: v.danger,
      })
      .then((ok) => {
        if (ok && !this.gone) this.run(body);
      });
    return { id: this.plan.id, title: this.plan.title, agents: v.count };
  }

  edit(change, via) {
    const body = P.editBody(this.plan, change);
    void this.call('/edit', body, via, (plan) => this.adopt(plan));
  }

  replan(skippedOnly, via) {
    const old = this.plan;
    const only = skippedOnly ? P.onlySkipped(old, this.progress) : null;
    void this.call('/replan', { rev: old.rev }, via, async (plan) => {
      this.live = false;
      this.open = true;
      this.adopt(plan);
      if (!only) return;
      const include = Object.fromEntries(plan.rows.map((r) => [r.ref, only[r.ref] === true]));
      this.adopt(await this.sdk.api.post(this.path('/edit'), { rev: plan.rev, include }, { via }));
    });
  }

  cancel(via) {
    void this.call('/cancel', {}, via, (plan) => this.adopt(plan));
  }

  // ---- the run: plan-step per row, plan-result at the end --------------------------------
  connect(url) {
    if (this.es || this.gone) return;
    const source = new EventSource(url || `${BASE}/stream?plan=${this.plan.id}`);
    this.es = source;
    for (const type of ['plan-step', 'plan-result', 'snapshot']) {
      source.addEventListener(type, (event) => {
        let data;
        try {
          data = JSON.parse(event.data);
        } catch {
          return;
        }
        P.foldProgress(this.progress, type, data);
        if (type === 'plan-step') this.paint();
        else void this.finish(source);
      });
    }
    source.onerror = () => {
      if (source.readyState === EventSource.CLOSED) void this.finish(source);
    };
  }

  async finish(source) {
    source.close();
    if (this.es !== source) return;
    this.es = null;
    const streamed = this.progress;
    try {
      this.plan = await this.sdk.api.get(this.path());
    } catch {
      // keep what the stream said
    }
    if (this.gone) return;
    if (this.plan.state === 'running')
      this.plan = { ...this.plan, state: streamed.result?.state ?? 'done' };
    const stored = P.newProgress(this.plan);
    this.progress = {
      rows: { ...stored.rows, ...streamed.rows },
      result: streamed.result || stored.result,
    };
    this.open = true;
    this.deps.onChange?.(this.plan);
    this.paint();
    // a card in view shows its result already; on a phone a toast covers the message box
    if (this.live && !this.inView()) {
      const failed = this.progress.result?.state === 'failed';
      this.sdk.ui.toast(`${this.plan.title}: ${P.summaryLine(this.plan, this.progress)}`, {
        tone: failed ? 'error' : 'info',
      });
    }
    this.live = false;
  }

  inView() {
    const box = (this.el.querySelector('.cc-pdet summary') || this.el).getBoundingClientRect();
    const x = box.left + box.width / 2;
    const top = document.elementFromPoint(x, box.top + box.height / 2);
    return !!top && this.el.contains(top);
  }

  paint() {
    if (this.gone) return;
    clearInterval(this.tick);
    drawPlan(this);
    const v = this.view();
    if (!v.open || v.left == null) return;
    this.tick = setInterval(() => {
      const left = P.secsLeft(this.plan, Date.now());
      if (left <= 0) return this.paint();
      const shown = this.el.querySelector('.cc-pexp');
      if (shown) shown.textContent = 'expires in ' + P.clock(left);
    }, 1000);
  }

  destroy() {
    this.gone = true;
    clearInterval(this.tick);
    this.es?.close();
    this.es = null;
    this.off();
  }
}

/**
 * @param {HTMLElement} el the empty card @param {object} plan
 * @param {{sdk, chip(ref: string): HTMLElement, onChange?(plan: object): void}} deps
 * @returns {{update(plan: object): void, openConfirm(): object|null, destroy(): void}}
 */
export function mountPlan(el, plan, deps) {
  const card = new Card(el, plan, deps);
  return {
    // a turn repaints with the plan as first proposed: only a newer rev replaces what is shown
    update(next) {
      if (next.rev <= card.plan.rev) return;
      card.adopt(next);
      card.paint();
    },
    openConfirm: () => card.openConfirm(),
    destroy: () => card.destroy(),
  };
}
