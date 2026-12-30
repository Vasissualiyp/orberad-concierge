// The concierge view, in the dock and in a workspace pane: the thread with its streaming turn, the
// highlight bar, the composer, and what happens when a chip or a button is pressed.

import { createComposer } from './composer.js';
import { hlLabel } from './highlight.js';
import { BASE, closeView, newest, openView, shared, usedView } from './shared.js';
import { follow } from './stream.js';
import { createActions } from './actions.js';
import { createThread } from './log.js';
import { button, drawTurn, el } from './thread.js';
import { askBody, engineChip, newTurn, segmentsOf } from './turnlogic.js';

const DELTA_MS = 250;

/** The factory of the dock and of the pane: both frames give the title and Close themselves. */
export function createView(host, _state, api) {
  const { sdk } = api;
  const highlights = shared.highlights;
  const turns = new Map(); // id -> {model, view, stored}
  let data = null;
  let live = null; // {id, stream}
  let asking = false;
  let stopAsked = false;
  let dead = false;
  let lastDelta = 0;
  let reload = null;
  let asked = 0; // how often the thread was asked for
  let shown = 0; // the last of them that counts
  const offs = [];

  const root = el('section', 'cc-view');
  root.setAttribute('role', 'region');
  root.setAttribute('aria-label', 'Concierge');
  const chip = el('span', 'cc-eng');
  const topic = iconButton('plus', 'New topic', () => newTopic());
  const gear = iconButton('gear', 'Settings', () => actions.openSettings());
  const head = el('header', 'cc-head', chip, el('span', 'cc-grow'), topic, gear);
  const bar = el('div', 'cc-hl');
  const barText = el('span', 'cc-hltxt');
  bar.append(
    el('i', 'cc-hldot'),
    barText,
    button('btn quiet', 'Frame', () => highlights.frame(true)),
    button('btn quiet', 'Clear', () => highlights.clear()),
  );
  const agentBar = el('div', 'cc-agentbar');
  const log = el('div', 'cc-log');
  log.setAttribute('role', 'log');
  log.setAttribute('aria-live', 'polite');
  log.tabIndex = 0;
  const veil = el('div', 'cc-veil', el('div', 'cc-veil-t', 'Drop to add to the concierge'));
  veil.setAttribute('aria-hidden', 'true');

  const actions = createActions(sdk, {
    state: () => data,
    reload: () => load(),
    highlights,
    turnDeps: () => turnDeps,
  });
  const turnDeps = {
    sdk,
    env: actions.env,
    envKey: actions.envKey,
    open: actions.openChip,
    menu: actions.openMenu,
    phone: () => sdk.state.get().ui.phone,
    thread: () => data?.thread.id,
    retry: (id, via) => retry(id, via),
  };

  const composer = createComposer({
    sdk,
    zone: root,
    send: (text, via, at) => ask(text, via, at),
    stop: () => stopTurn(),
    about: () => actions.about(turnDeps),
    card: (ref) => sdk.state.get().fleet?.cards?.[ref] ?? null,
    used: () => usedView(handle),
  });
  root.append(head, bar, agentBar, log, composer.el, veil);
  host.append(root);

  function iconButton(name, label, run) {
    const b = button('btn icon-btn', '', run, { 'aria-label': label, title: label });
    b.append(sdk.ui.icon(name));
    return b;
  }

  const thread = createThread(log, {
    sdk,
    turns,
    entry,
    drop,
    data: () => data,
    live: () => live?.id,
    pick: (text) => composer.set(text),
  });

  // ---- the state -------------------------------------------------------------------------
  function refused(error) {
    const owner = error.status === 403;
    const text = owner
      ? 'Only the owner can use the concierge.'
      : 'Could not load the thread: ' + error.message;
    log.replaceChildren(el('p', 'cc-err', text));
    if (owner) for (const node of [head, bar, agentBar, composer.el]) node.hidden = true;
  }

  async function load() {
    const nr = ++asked;
    let state;
    try {
      state = await sdk.api.get(`${BASE}/state`);
    } catch (error) {
      if (!dead && !data) refused(error);
      return;
    }
    // an answer whose body was cut off reads as nothing: the next change loads again
    if (dead || !state || nr <= shown) return;
    shown = nr;
    if (data && data.thread.id !== state.thread.id) {
      thread.forget();
      highlights.clear(); // a new topic, started elsewhere
    }
    data = state;
    paintHead();
    thread.draw();
    paintAgentBar();
    const run = state.running && state.thread.turns.find((t) => t.id === state.running);
    if (run && !live && !asking) {
      const model = { ...newTurn(run.id, run.q, run.at), spoken: run.spoken === true };
      attach(`${BASE}/stream?turn=${run.id}`, model);
    }
    paintComposer();
  }

  /** Once, however many changes arrive together. */
  function changed(event) {
    if (live && (!event?.id || event.id === live.id)) return;
    clearTimeout(reload);
    reload = setTimeout(load, 100);
  }

  function paintHead() {
    const c = engineChip(data.avail);
    chip.className = 'cc-eng ' + c.tone;
    chip.textContent = c.text;
    chip.title = c.title;
  }

  let bars = null; // what the agent bar returned
  async function paintAgentBar() {
    const promoted = data.thread.promoted;
    agentBar.hidden = !promoted;
    if (!promoted) {
      bars?.destroy?.();
      bars = null;
      agentBar.replaceChildren();
      return;
    }
    if (bars) return bars.update?.(promoted);
    try {
      const { mountAgentBar } = await import('./agentbar.js');
      if (!dead && !bars) bars = mountAgentBar(agentBar, promoted, { sdk, reload: load });
    } catch (error) {
      console.warn('no agent bar', error);
      agentBar.textContent = `The concierge runs as agent ${promoted.sid}.`;
    }
  }

  function paintComposer() {
    const promoted = data?.thread.promoted;
    composer.state({
      busy: asking || !!live,
      blocked: promoted
        ? `The concierge runs as agent ${promoted.sid}; open its chat to talk to it`
        : '',
    });
    topic.disabled = !!live || asking || !!promoted;
  }

  function paintHighlights(items) {
    bar.hidden = !items.size;
    const label = hlLabel(items);
    barText.textContent = `${items.size} highlighted` + (label ? ` (${label})` : '');
  }

  // ---- asking, streaming, stopping -------------------------------------------------------
  const emit = (name, detail) => sdk.events.emit(name, detail);
  const segment = (model, final) =>
    emit('concierge.segment', { turn: model.id, ...segmentsOf(model)[0], final });

  function attach(url, model) {
    live?.stream.close();
    let found = turns.get(model.id);
    if (!found) {
      found = entry(model);
      turns.set(model.id, found);
      thread.add(found.view.el);
    } else {
      found.model = model;
      found.stored = null;
    }
    let queued = false;
    const paint = () => {
      queued = false;
      found.view.paint(model);
    };
    emit('concierge.turn', { turn: model.id, state: 'running', spoken: model.spoken });
    log.setAttribute('aria-busy', 'true');
    live = { id: model.id, stream: null };
    live.stream = follow(url, model, {
      event(type, detail) {
        if (type === 'highlight') highlights.apply(detail, model.id);
        if (type === 'segment') segment(model, true);
        if (type === 'delta' && Date.now() - lastDelta >= DELTA_MS) {
          lastDelta = Date.now();
          segment(model, false);
        }
        if (!queued) {
          queued = true;
          requestAnimationFrame(paint);
        }
      },
      end() {
        if (live?.id === model.id) live = null;
        shown = asked; // what was asked for before may still call this turn running
        log.removeAttribute('aria-busy');
        paint();
        emit('concierge.turn', { turn: model.id, state: model.state, spoken: model.spoken });
        paintComposer();
        // a turn that runs in another process is followed by the change events
        if (model.state !== 'running') void load();
      },
    });
    paintComposer();
  }

  async function ask(text, via, { refs = [], noAbout = false, spoken = false } = {}) {
    if (asking || live) return false;
    const route = sdk.nav.current();
    const at = { route: route.page, agent: actions.about(turnDeps)?.agent, noAbout };
    const body = askBody(text, at, refs, via, spoken);
    if (!body) return false;
    asking = true;
    stopAsked = false;
    paintComposer();
    try {
      const ack = await sdk.api.post(`${BASE}/ask`, body, { via });
      attach(ack.stream, { ...newTurn(ack.turn, body.text, new Date().toISOString()), spoken });
      thread.toEnd();
      if (stopAsked) await stopTurn();
      return true;
    } catch (error) {
      sdk.ui.toast(error.message, { tone: 'error' });
      return false;
    } finally {
      asking = false;
      paintComposer();
    }
  }

  async function retry(id, via) {
    if (asking || live) return;
    asking = true;
    paintComposer();
    try {
      const { q = '', spoken = false } = turns.get(id)?.model ?? {};
      const ack = await sdk.api.post(`${BASE}/turns/${id}/retry`, {}, { via });
      attach(ack.stream, { ...newTurn(ack.turn, q, new Date().toISOString()), spoken });
      thread.toEnd();
    } catch (error) {
      sdk.ui.toast(error.message, { tone: 'error' });
    } finally {
      asking = false;
      paintComposer();
    }
  }

  async function stopTurn() {
    if (!live) {
      // pressed between Send and the server's answer: sent once the turn is known
      if (asking) stopAsked = true;
      return;
    }
    try {
      await sdk.api.post(`${BASE}/turns/${live.id}/stop`);
    } catch (error) {
      sdk.ui.toast(error.message, { tone: 'error' });
    }
  }

  async function newTopic() {
    const ok = await sdk.ui.confirm({
      title: 'New topic',
      body: 'Archive this thread and start a new one? The old one stays in the settings.',
      confirmLabel: 'New topic',
    });
    if (!ok) return;
    try {
      await sdk.api.post(`${BASE}/topic`, {}, { via: 'click' });
      highlights.clear();
      thread.forget();
      await load();
      composer.focus();
    } catch (error) {
      sdk.ui.toast(error.message, { tone: 'error' });
    }
  }

  // keys typed here are the concierge's: the list behind must not move (c still toggles the dock)
  root.addEventListener('keydown', (e) => {
    if (e.ctrlKey || e.metaKey) return;
    if (e.key === 'Escape') {
      if (e.defaultPrevented) return;
      e.preventDefault();
      e.stopPropagation();
      if (live || asking) void stopTurn();
      else document.activeElement?.blur();
      return;
    }
    if (e.key !== 'c' || e.target === composer.box) e.stopPropagation();
  });
  root.addEventListener('pointerdown', () => usedView(handle));

  function entry(model, stored = null) {
    return { model, view: drawTurn(model, turnDeps), stored };
  }

  function drop(id) {
    turns.get(id)?.view.destroy();
    turns.delete(id);
  }

  const handle = {
    insert: (text, opts) => composer.insert(text, opts),
    text: () => composer.text(),
    submit: (via) => void composer.submit(via),
    async ask(text, via, spoken) {
      composer.set(text);
      if (!(await composer.submit(via, { spoken }))) throw new Error('the question was not sent');
      return { turn: live?.id };
    },
    model: (id) => turns.get(id)?.model ?? null,
    set: (text, opts) => composer.set(text, opts),
    stop: () => void stopTurn(),
    promoted: () => !!data?.thread.promoted,
    // in the order of the log: an older turn may have been loaded later
    openConfirm: () => newest(log.children, (el) => turns.get(el.dataset.id)?.view.openConfirm()),
  };
  openView(handle);

  paintHighlights(highlights.items());
  agentBar.hidden = true;
  offs.push(
    highlights.onChange(paintHighlights),
    sdk.events.on('x.concierge.changed', changed),
    sdk.nav.onChange(() => composer.paintAbout()),
    sdk.state.subscribe(
      (s) => s.fleet?.rev,
      () => {
        composer.paintAbout();
        for (const t of turns.values()) t.view.paint();
      },
    ),
  );
  paintComposer();
  void load();

  return {
    update() {
      composer.paintAbout();
    },
    focus() {
      if (!sdk.state.get().ui.phone) composer.focus();
    },
    destroy() {
      dead = true;
      clearTimeout(reload);
      live?.stream.close();
      live = null;
      for (const off of offs) off();
      for (const id of [...turns.keys()]) drop(id);
      thread.destroy();
      bars?.destroy?.();
      composer.destroy();
      closeView(handle);
      root.remove();
    },
  };
}
