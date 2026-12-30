// The box of the questions: the About chip, the dropped items, what other plugins put beside it,
// the counter and Send or Stop. A plugin's hook can make Send wait; the box is read after it.

import { mountDrop } from './drop.js';
import { runHooks, shared } from './shared.js';
import { button, el, viaOf } from './thread.js';
import { MAX_Q } from './turnlogic.js';

const COUNT_FROM = 3000;
const OFFLINE = 'You are offline: nothing was sent.';

/**
 * @param {object} deps {sdk, send(text, via), stop(), about() -> {agent, chip}|null, card(ref),
 *   used()}
 */
export function createComposer(deps) {
  const { sdk } = deps;
  const root = el('form', 'cc-comp');
  root.noValidate = true;
  const about = el('div', 'cc-about');
  const note = el('p', 'cc-note');
  note.setAttribute('role', 'status');
  const slot = el('div', 'cc-slot');
  const box = el('textarea', 'cc-ta');
  box.rows = 1;
  box.maxLength = MAX_Q;
  box.placeholder = 'Ask about the fleet';
  box.setAttribute('aria-label', 'Ask the concierge');
  const send = button('cc-send', '', (e) => void submit(viaOf(e)), { 'aria-label': 'Send' });
  send.title = 'Send';
  send.append(sdk.ui.icon('send'));
  const stop = button('cc-stop', '', () => deps.stop(), { 'aria-label': 'Stop' });
  stop.title = 'Stop (Esc)';
  stop.append(sdk.ui.icon('stop'));
  const count = el('span', 'cc-count');
  const drops = mountDrop(deps.zone, {
    card: deps.card,
    toast: (text) => sdk.ui.toast(text, { tone: 'warn' }),
    empty: () => box,
  });
  root.append(about, drops.el, el('div', 'cc-row', box, stop, send), slot, note, count);

  let busy = false;
  let blocked = ''; // why nothing can be sent
  let noAbout = false;
  let sending = false;
  let aboutRef = null;

  function paint() {
    const offline = navigator.onLine === false;
    box.disabled = !!blocked;
    send.disabled = !!blocked || offline || busy || sending;
    send.hidden = busy;
    stop.hidden = !busy;
    const text = blocked || (offline ? OFFLINE : '');
    note.hidden = !text;
    note.textContent = text;
  }
  function grow() {
    box.style.height = 'auto';
    box.style.height = Math.min(box.scrollHeight + 2, 200) + 'px';
    count.hidden = box.value.length < COUNT_FROM;
    count.textContent = `${box.value.length} / ${MAX_Q}`;
  }
  function paintAbout() {
    const found = deps.about();
    if (found?.agent !== aboutRef) {
      aboutRef = found?.agent ?? null;
      noAbout = false;
    }
    about.hidden = !found || noAbout;
    if (about.hidden) return;
    const remove = button(
      'cc-x',
      '✕',
      () => {
        noAbout = true;
        paintAbout();
        box.focus();
      },
      { 'aria-label': 'Remove the agent from the question' },
    );
    about.replaceChildren('About: ', found.chip(), remove);
  }

  async function submit(via = 'click', { spoken = false } = {}) {
    if (busy || sending || blocked || navigator.onLine === false) return false;
    if (!box.value.trim() && !shared.hooks.size) return false;
    sending = true;
    paint();
    try {
      if (!(await runHooks())) {
        sdk.ui.toast('Not sent: an add-on failed. Your text is still here.', { tone: 'error' });
        return false;
      }
      const text = box.value;
      if (!text.trim()) return false;
      const sent = await deps.send(text, via, { refs: drops.refs(), noAbout, spoken });
      if (sent) {
        if (box.value === text) box.value = '';
        drops.clear();
        grow();
      }
      return sent;
    } finally {
      sending = false;
      paint();
    }
  }

  root.addEventListener('submit', (e) => e.preventDefault());
  box.addEventListener('input', grow);
  box.addEventListener('focus', () => deps.used());
  box.addEventListener('keydown', (e) => {
    const phone = sdk.state.get().ui.phone;
    if (e.key !== 'Enter' || e.shiftKey || e.isComposing || phone) return;
    e.preventDefault();
    void submit('key');
  });
  const onNet = () => paint();
  window.addEventListener('online', onNet);
  window.addEventListener('offline', onNet);

  const chat = {
    insert(text, { focus = true } = {}) {
      const { selectionStart: a, selectionEnd: b } = box;
      box.setRangeText(String(text), a, b, 'end');
      grow();
      if (focus) box.focus();
    },
    set(text, { focus = true } = {}) {
      box.value = text;
      grow();
      if (focus) box.focus();
    },
    text: () => ({ value: box.value, start: box.selectionStart, end: box.selectionEnd }),
    submit,
    beforeSend(fn) {
      shared.hooks.add(fn);
      return () => shared.hooks.delete(fn);
    },
  };
  const mounted = [];
  const items = [...sdk.points.items('concierge.composer_actions')];
  for (const item of items.sort((a, b) => (a.order ?? 100) - (b.order ?? 100))) {
    const host = el('span', 'cc-action');
    slot.append(host);
    try {
      mounted.push(item.mount(host, { sdk, phone: sdk.state.get().ui.phone, ...chat }));
    } catch (error) {
      console.warn(`composer action ${item.id} failed`, error);
    }
  }
  paint();
  paintAbout();
  count.hidden = true;

  return {
    el: root,
    box,
    ...chat,
    state(next) {
      busy = next.busy;
      blocked = next.blocked;
      paint();
    },
    paintAbout,
    focus: () => box.focus(),
    destroy() {
      window.removeEventListener('online', onNet);
      window.removeEventListener('offline', onNet);
      for (const view of mounted) view?.destroy?.();
      drops.destroy();
    },
  };
}
