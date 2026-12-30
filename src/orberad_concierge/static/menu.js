// The command menu of a chip: copyable commands the server built (GET commands); nothing here
// composes one. A popover at the pointer on a desktop (role=menu, arrows, Enter copies, Escape
// returns to the chip), a sheet on a phone.

import { BASE } from './shared.js';
import { button, el } from './thread.js';

const FROM_OPTION = 'orberad.concierge.from';
const CACHE_MS = 60000;
const cache = new Map(); // 'target|from' -> {at, answer}

export function commandsFrom() {
  try {
    return localStorage.getItem(FROM_OPTION) || 'other';
  } catch {
    return 'other';
  }
}

export function setCommandsFrom(value) {
  try {
    localStorage.setItem(FROM_OPTION, value);
  } catch {
    // without storage the choice lasts for this menu only
  }
}

function load(sdk, target, from) {
  const key = target + '|' + from;
  const held = cache.get(key);
  if (held && Date.now() - held.at < CACHE_MS) return held.answer;
  const answer = sdk.api.get(`${BASE}/commands`, { target, from });
  cache.set(key, { at: Date.now(), answer });
  answer.catch(() => cache.delete(key));
  return answer;
}

let open = null; // the popover that is there

function closeMenu() {
  if (!open) return;
  const was = open;
  open = null;
  document.removeEventListener('pointerdown', was.away, true);
  was.offNav();
  was.el.remove();
  if (was.back?.isConnected) was.back.focus({ preventScroll: true });
}

/** Copy `text`; when the browser refuses, show it selected in a read-only field. */
async function copy(sdk, text, said) {
  if (await sdk.ui.copy(text)) {
    sdk.ui.toast(said || 'Copied: ' + (text.length > 70 ? text.slice(0, 69) + '…' : text));
    return;
  }
  const field = el('input');
  field.readOnly = true;
  field.value = text;
  field.setAttribute('aria-label', 'Copy this by hand');
  sdk.ui.sheet('Copy by hand', field);
  field.select();
}

function item(sdk, label, code, run) {
  const out = button('cc-mi', '', run, { role: 'menuitem', tabindex: '-1' });
  out.append(el('span', 'cc-mil', label));
  if (code) {
    out.append(el('code', '', code));
    out.title = code;
  }
  out.append(sdk.ui.icon('copy'));
  return out;
}

function hostChoice(from, hosts, change) {
  const select = el(
    'select',
    'cc-select',
    ...[['other', 'another machine'], ...hosts.map((n) => [n, n])].map(([value, label]) => {
      const option = el('option', '', label);
      option.value = value;
      return option;
    }),
  );
  select.value = from;
  select.setAttribute('aria-label', 'Commands are for');
  select.addEventListener('change', () => change(select.value));
  return el('label', 'cc-mfrom', el('span', '', 'Commands are for:'), select);
}

function keys(body, done) {
  body.addEventListener('keydown', (e) => {
    const items = [...body.querySelectorAll('[role=menuitem]')];
    const i = items.indexOf(document.activeElement);
    const go = (n) => {
      e.preventDefault();
      e.stopPropagation();
      items[(n + items.length) % items.length]?.focus();
    };
    if (e.key === 'ArrowDown') go(i + 1);
    else if (e.key === 'ArrowUp') go(i - 1);
    else if (e.key === 'Home') go(0);
    else if (e.key === 'End') go(items.length - 1);
    else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      done();
    } else if (e.key === 'Tab' && e.target.tagName !== 'SELECT' && i >= 0 && e.shiftKey) done();
    // a letter typed here is not one of the page's keys
    else if (e.key.length === 1) e.stopPropagation();
  });
}

function popover(sdk, body, { anchor, x, y }) {
  const host = anchor?.closest?.('dialog[open]') ?? document.body;
  host.append(body);
  place(body, x, y);
  const away = (e) => {
    if (!body.contains(e.target)) closeMenu();
  };
  document.addEventListener('pointerdown', away, true);
  open = { el: body, back: anchor, away, offNav: sdk.nav.onChange(closeMenu) };
}

/** Inside the window, at the pointer. */
function place(body, x, y) {
  const fit = (at, size, max) => Math.max(8, Math.min(at, max - size - 8));
  body.style.left = fit(x, body.offsetWidth, window.innerWidth) + 'px';
  body.style.top = fit(y, body.offsetHeight, window.innerHeight) + 'px';
}

/**
 * @param {{sdk, target: string, anchor: HTMLElement, x: number, y: number, phone: boolean,
 *   route?: string}} o
 */
export async function openMenu(o) {
  const { sdk, phone } = o;
  closeMenu();
  const from = commandsFrom();
  const body = el('div', 'cc-menu', el('p', 'cc-mnote', 'Loading…'));
  body.setAttribute('role', 'menu');
  body.setAttribute('aria-label', 'Commands');
  let sheet = null;
  if (phone) sheet = sdk.ui.sheet('Commands', body);
  else popover(sdk, body, o);
  const done = () => {
    closeMenu();
    sheet?.close();
  };
  keys(body, done);

  let answer;
  try {
    answer = await load(sdk, o.target, from);
  } catch (error) {
    // a machine of the stored choice may be gone: ask again for another one
    if (from !== 'other' && error.status === 400) {
      setCommandsFrom('other');
      done();
      return openMenu(o);
    }
    body.replaceChildren(el('p', 'cc-mnote', error.message || 'No commands for this'));
    return;
  }
  if (!body.isConnected) return;
  const items = answer.commands.map((c) =>
    item(sdk, c.label, c.cmd, () => {
      done();
      void copy(sdk, c.cmd);
    }),
  );
  const foot = el(
    'div',
    'cc-mfoot',
    hostChoice(from, answer.hosts, (value) => {
      setCommandsFrom(value);
      done();
      void openMenu(o);
    }),
  );
  if (o.route) {
    foot.append(
      item(sdk, 'Copy link', '', () => {
        done();
        void copy(sdk, location.origin + o.route, 'Link copied');
      }),
    );
  }
  body.replaceChildren(el('div', 'cc-mlist', ...items), foot);
  if (!phone) place(body, o.x, o.y);
  items[0]?.focus({ preventScroll: true });
}
