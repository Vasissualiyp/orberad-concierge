// One turn's events from the server, folded into its model. The stream is closed when the turn is
// done, so that the browser does not ask again.

import { EVENTS, applyEvent } from './turnlogic.js';

/**
 * @param {string} url @param {object} model
 * @param {{event(type: string, data: any): void, end(): void}} on
 */
export function follow(url, model, on) {
  const source = new EventSource(url);
  let over = false;
  const close = () => {
    over = true;
    source.close();
  };
  const end = () => {
    if (over) return;
    close();
    on.end();
  };
  for (const type of EVENTS) {
    source.addEventListener(type, (event) => {
      // `error` is also the browser's own name for a lost connection, which carries no data
      if (over || !(event instanceof MessageEvent)) return;
      let data;
      try {
        data = JSON.parse(event.data);
      } catch {
        return;
      }
      applyEvent(model, type, data);
      on.event(type, data);
      if (type === 'done') end();
    });
  }
  source.onerror = () => {
    if (source.readyState === EventSource.CLOSED) end();
  };
  return { close };
}
