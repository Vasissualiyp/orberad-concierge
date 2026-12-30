// What the views of one page share: the highlight set, the hooks that wait before a send, the view
// that was used last, and the service `concierge` 1.1 that other plugins call.

import { askBody, segmentsOf, fromTurn } from './turnlogic.js';

export const BASE = '/api/x/concierge';
const HOOK_MS = 30000;

export const shared = {
  /** @type {any} */ highlights: null,
  /** @type {Set<() => any>} */ hooks: new Set(),
  /** @type {any[]} the open views, the one used last at the end */ views: [],
};

const lastView = () => shared.views[shared.views.length - 1] || null;

export function openView(view) {
  shared.views.push(view);
}

export function usedView(view) {
  closeView(view);
  shared.views.push(view);
}

export function closeView(view) {
  const i = shared.views.indexOf(view);
  if (i >= 0) shared.views.splice(i, 1);
}

/** What `ask` answers for the last of `items` that has an answer, else null. */
export function newest(items, ask) {
  for (const item of [...items].reverse()) {
    const found = ask(item);
    if (found) return found;
  }
  return null;
}

/**
 * Run the hooks one after another, all together within 30 s. One that throws, rejects or is late
 * is dropped and stops the send (false).
 */
export async function runHooks(hooks = shared.hooks, limit = HOOK_MS) {
  const end = Date.now() + limit;
  for (const fn of [...hooks]) {
    let timer;
    try {
      const late = new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error('late')), Math.max(0, end - Date.now()));
      });
      await Promise.race([Promise.resolve().then(fn), late]);
    } catch (error) {
      console.warn('a concierge send hook failed', error);
      hooks.delete(fn);
      return false;
    } finally {
      clearTimeout(timer);
    }
  }
  return true;
}

/** The service `concierge` 1.1 of this page. */
export function createService(sdk) {
  const posted = async (text, via, spoken) => {
    const route = sdk.nav.current();
    const agent = route.page === 'agents' && route.rest ? route.rest : null;
    const body = askBody(text, { route: route.page, agent }, [], via, spoken);
    if (!body) throw new Error('a question has 1 to 4000 characters');
    return { turn: (await sdk.api.post(`${BASE}/ask`, body, { via })).turn };
  };
  return {
    /** The same as the Send button; `via` says that a person acted, `spoken` that the answer
     * will be heard. */
    ask(text, { via, spoken } = {}) {
      if (via !== 'click' && via !== 'key') return Promise.reject(new Error('ask needs via'));
      const view = lastView();
      const heard = spoken === true;
      return view ? view.ask(text, via, heard) : posted(text, via, heard);
    },
    insert: (text, opts) => lastView()?.insert(text, opts),
    set: (text, opts) => lastView()?.set(text, opts),
    text: () => lastView()?.text() ?? { value: '', start: 0, end: 0 },
    submit: (via) => lastView()?.submit(via),
    beforeSend(fn) {
      shared.hooks.add(fn);
      return () => shared.hooks.delete(fn);
    },
    async segments(turnId) {
      const model = lastView()?.model(turnId);
      if (model) return segmentsOf(model);
      const state = await sdk.api.get(`${BASE}/state`);
      const turn = state.thread.turns.find((t) => t.id === turnId);
      return turn ? segmentsOf(fromTurn(turn)) : [];
    },
    /** The Stop button. */
    stop: () => lastView()?.stop(),
    promoted: () => lastView()?.promoted() ?? false,
    /** The plans of this thread that wait for a person, oldest first, as the server has them. */
    async openPlans() {
      const { plans_open: ids } = await sdk.api.get(`${BASE}/state`);
      const plans = await Promise.all(ids.map((id) => sdk.api.get(`${BASE}/plans/${id}`)));
      return plans
        .filter((plan) => plan.state === 'proposed')
        .map(({ id, title, rows }) => ({
          id,
          title,
          agents: rows.filter((row) => row.include).length,
        }));
    },
    /** Opens the question of the newest plan whose button works; says which, or null. */
    openConfirm: () => lastView()?.openConfirm() ?? null,
  };
}
