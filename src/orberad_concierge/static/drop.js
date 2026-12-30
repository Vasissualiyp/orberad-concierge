// Dropping agents and groups on the concierge: they become removable chips above the composer and
// go with the next question as references (ids only; the server resolves every id itself). The
// pure part needs no DOM.

export const MAX = 10;
const OK = { agent: /^[^/\s]+\/[^/\s]+$/, group: /^[^\x00-\x1f\x7f<>`]{1,120}$/ }; // eslint-disable-line no-control-regex
const GLYPH = { agent: '◉', group: '◎' };

/** The chip of a dropped item `{kind, ref, label}`, or null when the dock does not take it. */
export function accept(item) {
  if (!item || !Object.hasOwn(OK, item.kind) || item.ref == null) return null;
  const ref = String(item.ref).trim();
  if (!OK[item.kind].test(ref) || ref.length > 200) return null;
  const label = String(item.label || '')
    .replace(/\s+/g, ' ')
    .slice(0, 80);
  return { kind: item.kind, ref, label };
}

/** The item of a core drop: agent `{ref, sid}`, group `{id, name}`. */
export function itemOf(kind, payload) {
  if (!payload) return null;
  if (kind === 'agent') return accept({ kind, ref: payload.ref, label: payload.sid });
  if (kind === 'group') return accept({ kind, ref: payload.id, label: payload.name });
  return null;
}

/** Add to the chip list: {list, added, why?: 'full'|'dup'|'no'}. The list is never mutated. */
export function add(list, item) {
  const c = accept(item);
  if (!c) return { list, added: false, why: 'no' };
  if (list.some((x) => x.kind === c.kind && x.ref === c.ref))
    return { list, added: false, why: 'dup' };
  if (list.length >= MAX) return { list, added: false, why: 'full' };
  return { list: [...list, c], added: true };
}

export const remove = (list, i) => list.filter((_, j) => j !== i);

/** The wire form: ids only. */
export const refs = (list) => list.map((c) => ({ kind: c.kind, id: c.ref }));

/** What a chip shows: {glyph, text, sub, aria} (an agent: its id and place; a group: its
 * name). */
export function view(c, card) {
  const text = c.label || c.ref;
  const sub = c.kind === 'agent' ? (card && card.place) || '' : '';
  return { glyph: GLYPH[c.kind], text, sub, aria: `${c.kind} ${text}${sub ? ' ' + sub : ''}` };
}

function chip(c, i, deps) {
  const v = view(c, c.kind === 'agent' ? deps.card(c.ref) : null);
  const el = document.createElement('span');
  el.className = 'cc-dchip';
  el.tabIndex = 0;
  el.setAttribute('role', 'listitem');
  el.setAttribute('aria-label', v.aria + ', press Delete to remove');
  el.dataset.kind = c.kind;
  const part = (tag, cls, text) => {
    const node = document.createElement(tag);
    node.className = cls;
    node.textContent = text;
    return node;
  };
  const glyph = part('span', 'cc-dg', v.glyph);
  glyph.setAttribute('aria-hidden', 'true');
  const del = part('button', 'cc-dx', '×');
  del.type = 'button';
  del.tabIndex = -1;
  del.setAttribute('aria-label', 'Remove ' + v.text);
  del.addEventListener('click', () => deps.remove(i));
  el.addEventListener('keydown', (e) => {
    if (e.key !== 'Delete' && e.key !== 'Backspace') return;
    e.preventDefault();
    e.stopPropagation();
    deps.remove(i);
  });
  el.append(glyph, part('b', '', v.text), ...(v.sub ? [part('i', '', v.sub)] : []), del);
  return el;
}

/**
 * The chips of one view, fed by the `orberad:concierge-drop` event of its drop target.
 * deps: {card(ref), toast(text), empty() -> the element to focus when the last chip goes}.
 * @returns {{el: HTMLElement, refs(): object[], clear(): void, destroy(): void}}
 */
export function mountDrop(viewEl, deps) {
  let list = [];
  const el = document.createElement('div');
  el.className = 'cc-drops';
  el.setAttribute('role', 'list');
  el.setAttribute('aria-label', 'Items for the concierge');
  el.hidden = true;
  function paint() {
    el.hidden = !list.length;
    el.replaceChildren(
      ...list.map((c, i) =>
        chip(c, i, {
          card: deps.card,
          remove(at) {
            list = remove(list, at);
            paint();
            (el.children[Math.min(at, list.length - 1)] || deps.empty()).focus();
          },
        }),
      ),
    );
  }
  function dropped(event) {
    const item = itemOf(event.detail?.kind, event.detail?.payload);
    if (!item) return;
    const r = add(list, item);
    if (r.added) {
      list = r.list;
      paint();
    } else if (r.why === 'full') deps.toast(`At most ${MAX} items`);
  }
  viewEl.addEventListener('orberad:concierge-drop', dropped);
  return {
    el,
    refs: () => refs(list),
    clear() {
      list = [];
      paint();
    },
    destroy: () => viewEl.removeEventListener('orberad:concierge-drop', dropped),
  };
}
