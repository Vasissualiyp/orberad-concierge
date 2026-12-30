// The bar of a promoted concierge: the agent it runs as, its state, its chat, the way back to
// quick mode, and a line when it waits for the person. The agent's conversation is in its own
// chat; the concierge never answers it.

import { BASE } from './shared.js';
import { button, el, viaOf } from './thread.js';
import { stateWord } from './planlogic.js';

const GRACE_MS = 20000; // a freshly started agent is not in the fleet at once
const NEEDS = {
  needs_permission: 'The agent is asking for a permission',
  waiting_input: 'The agent asked a question',
  error: 'The agent hit an error',
  limited: 'The agent hit its usage limit',
};

/** The banner line for the promoted agent's state, or null. */
export const needsLine = (card) => (card && NEEDS[card.state]) || null;

/**
 * @param {HTMLElement} host @param {{ref: string, sid: string}} promoted
 * @param {{sdk, reload(): Promise<void>}} deps
 * @returns {{update(promoted): void, destroy(): void}}
 */
export function mountAgentBar(host, promoted, { sdk, reload }) {
  let agent = promoted;
  let born = Date.now();
  let asked = false; // the state was read again because the agent ended
  const dot = el('i', 'cc-dot');
  const name = el('b', '', '');
  const state = el('span', 'cc-agstate');
  const openChat = button('btn', 'Open its chat', () => sdk.nav.go(sdk.nav.agent(agent.ref)));
  const back = button('btn quiet', 'Return to quick mode', (e) => void leave(viaOf(e)));
  const needs = el('p', 'cc-banner');
  needs.setAttribute('role', 'status');
  const row = el('div', 'cc-agrow', dot, name, state, el('span', 'cc-grow'));
  host.replaceChildren(row, el('div', 'cc-agacts', openChat, back), needs);

  function paint() {
    const card = sdk.state.get().fleet?.cards?.[agent.ref];
    const gone = !card && Date.now() - born > GRACE_MS;
    const now = card ? card.state : gone ? 'gone' : 'starting';
    name.textContent = 'Agent ' + agent.sid;
    state.textContent = card ? stateWord(card.state) : now;
    row.dataset.state = now;
    const line = needsLine(card);
    needs.hidden = !line && !gone;
    needs.replaceChildren(
      gone
        ? 'This agent is gone from the fleet.'
        : line
          ? `${line} — open its chat. The concierge never answers it.`
          : '',
    );
    // the server returns to quick mode by itself when it is asked for its state
    if ((gone || card?.state === 'dead') && !asked) {
      asked = true;
      void reload();
    }
  }

  async function leave(via) {
    const ok = await sdk.ui.confirm({
      title: 'Return to quick mode',
      body:
        `Agent ${agent.sid} keeps running; the concierge goes back to answering from the ` +
        'fleet’s records, with a summary of what the agent did.',
      confirmLabel: 'Return to quick mode',
    });
    if (!ok) return;
    try {
      await sdk.api.post(`${BASE}/demote`, {}, { via });
      await reload();
    } catch (error) {
      sdk.ui.toast(error.message, { tone: 'error' });
    }
  }

  const off = sdk.state.subscribe((s) => s.fleet?.rev, paint);
  const late = setTimeout(paint, GRACE_MS + 100);
  paint();
  return {
    update(next) {
      if (next.ref !== agent.ref) {
        born = Date.now();
        asked = false;
      }
      agent = next;
      paint();
    },
    destroy() {
      off();
      clearTimeout(late);
      host.replaceChildren();
    },
  };
}
