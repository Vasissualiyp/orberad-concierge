// What a chip or the Settings button does: the fleet a chip is made of, going to what it names,
// its command menu and the settings sheet (the last two load when first used).

import { agentName, chipButton } from './chips.js';

export function createActions(sdk, { state, reload, highlights, turnDeps }) {
  function env() {
    const store = sdk.state.get();
    const page = sdk.points.get('core.pages', 'timeline');
    return {
      cards: new Map(Object.entries(store.fleet?.cards || {})),
      groups: new Map((store.fleet?.groups || []).map((g) => [g.id, g])),
      pages: { timeline: page && store.session?.features?.timeline ? page.route : null },
    };
  }

  /** What a chip depends on, so that a turn is redrawn only when one of them changed. */
  function envKey() {
    const e = env();
    const cards = [...e.cards.values()].map((c) => c.ref + c.state);
    return cards.join() + [...e.groups.keys()].join() + e.pages.timeline;
  }

  async function openSettings() {
    try {
      const settings = await import('./settings.js');
      await settings.openSettings({ sdk, state: state(), reload, turnDeps: turnDeps() });
    } catch (error) {
      console.warn('no settings sheet', error);
      sdk.ui.toast('The settings are not available.', { tone: 'warn' });
    }
  }

  function openGroup(gid, label) {
    const members = Object.values(sdk.state.get().fleet?.cards || {}).filter(
      (c) => c.group_id === gid && !c.sub && c.state !== 'dead',
    );
    highlights.replace(
      members.map((c) => ({ kind: 'agent', ref: c.ref })),
      label,
    );
    sdk.nav.go('/app/agents');
  }

  function openChip(r) {
    const go = r.go;
    if (go.act === 'settings') return openSettings();
    if (go.act === 'group') return openGroup(go.gid, r.label);
    return sdk.nav.go(go.agent ? sdk.nav.agent(go.agent) : go.route);
  }

  async function openMenu({ target, anchor, x, y, go }) {
    try {
      const menu = await import('./menu.js');
      const route = go?.agent ? sdk.nav.agent(go.agent) : go?.route;
      const phone = sdk.state.get().ui.phone;
      await menu.openMenu({ sdk, target, anchor, x, y, phone, route });
    } catch (error) {
      console.warn('no command menu', error);
      sdk.ui.toast('The command menu is not available.', { tone: 'warn' });
    }
  }

  /** The agent of the page behind, for the "About:" chip and the question. */
  function about(chipDeps) {
    const route = sdk.nav.current();
    if (route.page !== 'agents' || !route.rest) return null;
    const card = sdk.state.get().fleet?.cards?.[route.rest];
    if (!card) return null;
    const chip = { kind: 'agent', ref: card.ref, sid: card.sid, label: agentName(card, card.sid) };
    return { agent: card.ref, chip: () => chipButton('A:' + card.sid, chip, chipDeps) };
  }

  return { about, env, envKey, openSettings, openChip, openMenu };
}
