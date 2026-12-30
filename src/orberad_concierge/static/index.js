// The browser side of the concierge: the dock and the workspace pane, the badge of highlighted
// agents, the drop target, the graph rings, the service `concierge` 1.1 and the two points that
// other plugins contribute to.

import { graphLayer } from './graphlayer.js';
import { createHighlights } from './highlight.js';
import { createService, shared } from './shared.js';

const loadView = () => import('./view.js').then((m) => m.createView);

function badge(highlights) {
  return {
    id: 'concierge.hl',
    place: 'card',
    order: 90,
    render(card) {
      const found = highlights.items().get('a:' + card.ref);
      if (!found) return null;
      const said = found.label ? `: ${found.label}` : '';
      return {
        glyph: '✦',
        tone: found.strength === 'primary' ? 'accent' : 'muted',
        label: 'Highlighted by the concierge' + said,
      };
    },
  };
}

export function register(sdk) {
  sdk.points.define('concierge.composer_actions', {
    key: 'id',
    doc: 'Controls beside the message box: {id, order?, mount(el, ctx) => {destroy()}}',
  });
  sdk.points.define('concierge.turn_actions', {
    key: 'id',
    doc: 'Under a finished turn: {id, order?, applies(turn), mount(el, ctx) => {update, destroy}}',
  });
  const highlights = createHighlights(sdk);
  shared.highlights = highlights;

  sdk.points.contribute('core.docks', {
    id: 'concierge',
    title: 'Concierge',
    icon: 'chat',
    key: 'c',
    load: loadView,
  });
  sdk.points.contribute('core.panels', {
    type: 'concierge',
    title: 'Concierge',
    icon: 'chat',
    multiple: false,
    defaultState: {},
    load: loadView,
  });
  sdk.points.contribute('core.badges', badge(highlights));
  sdk.points.contribute('core.graph_layers', graphLayer(highlights));
  sdk.points.contribute('core.drop_targets', {
    id: 'concierge',
    accepts: (kind) => kind === 'agent' || kind === 'group',
    zone: '.cc-view',
    drop(payload, ctx) {
      const detail = { kind: ctx.kind, payload };
      ctx.el.dispatchEvent(new CustomEvent('orberad:concierge-drop', { bubbles: true, detail }));
    },
  });
  sdk.services.provide('concierge', createService(sdk), '1.1');
}
