// The list of turns in the log: drawn again from the server's state without losing what did not
// change, older turns on demand, and the empty state with its three example questions.

import { BASE } from './shared.js';
import { stayAtEnd } from './stay.js';
import { button, el } from './thread.js';
import { examplePrompts, fromTurn } from './turnlogic.js';

/**
 * @param {HTMLElement} log @param {object} deps {sdk, turns: Map, entry(model, stored), drop(id),
 *   data() -> the state, live() -> the id of the streaming turn, pick(text)}
 */
export function createThread(log, deps) {
  const { sdk, turns } = deps;
  let older = []; // turns loaded with "Load earlier questions"
  let olderMore = false;

  const stay = stayAtEnd(log);

  function emptyState() {
    const buttons = examplePrompts(new Date()).map((text) =>
      button('cc-ex', text, () => deps.pick(text)),
    );
    return el(
      'div',
      'cc-empty',
      el('h3', '', 'Ask anything about your fleet'),
      ...buttons,
      el('p', '', 'Answers come from the fleet’s records; actions always ask you first.'),
    );
  }

  const summaryOf = (thread) =>
    thread.summary
      ? el(
          'details',
          'cc-summary',
          el('summary', '', 'Earlier conversation (summary)'),
          el('p', '', thread.summary),
        )
      : null;

  /** The entry of one stored turn, drawn again only when it changed. */
  function held(stored) {
    let found = turns.get(stored.id);
    const json = JSON.stringify(stored);
    // a turn that streamed here to its end is already drawn: drawing it again would throw away
    // what the person has ticked in its plan card
    const streamed = found?.stored === null && found.model.state === stored.state;
    if (streamed && stored.state !== 'running') found.stored = json;
    else if (stored.id !== deps.live() && found?.stored !== json) {
      deps.drop(stored.id);
      found = deps.entry(fromTurn(stored), json);
      turns.set(stored.id, found);
    }
    return found;
  }

  /** Only what is new or gone is touched: a node taken out and put back loses the focus in it. */
  function place(nodes) {
    for (const old of [...log.children]) {
      if (nodes.includes(old)) continue;
      stay.unwatch(old);
      old.remove();
    }
    nodes.forEach((node, i) => {
      if (log.children[i] === node) return;
      log.insertBefore(node, log.children[i] || null);
      stay.watch(node);
    });
  }

  /** A turn that was just asked. */
  function add(node) {
    place([...log.children].filter((old) => !old.matches('.cc-empty')).concat(node));
  }

  function draw() {
    const thread = deps.data().thread;
    const listed = [...older, ...thread.turns.filter((t) => !older.some((o) => o.id === t.id))];
    const keep = new Set(listed.map((t) => t.id));
    const live = deps.live();
    for (const id of turns.keys()) if (!keep.has(id) && id !== live) deps.drop(id);
    const nodes = listed
      .map(held)
      .filter(Boolean)
      .map((t) => t.view.el);
    // a turn asked here that the answer of the server does not hold yet
    if (live && !keep.has(live) && turns.has(live)) nodes.push(turns.get(live).view.el);
    const more = older.length ? olderMore : thread.more;
    const load = more ? button('btn quiet cc-older', 'Load earlier questions', loadOlder) : null;
    const empty = !nodes.length && !thread.summary ? emptyState() : null;
    place([summaryOf(thread), load, empty, ...nodes].filter(Boolean));
    for (const t of turns.values()) t.view.paint();
  }

  async function loadOlder() {
    const first = older[0] || deps.data().thread.turns[0];
    try {
      const state = await sdk.api.get(`${BASE}/state`, { before: first.seq });
      older = [...state.thread.turns, ...older];
      olderMore = state.thread.more;
      const height = log.scrollHeight;
      draw();
      log.scrollTop += log.scrollHeight - height;
    } catch (error) {
      sdk.ui.toast(error.message, { tone: 'error' });
    }
  }

  return {
    draw,
    add,
    toEnd: stay.toEnd,
    destroy: stay.destroy,
    forget() {
      older = [];
    },
  };
}
