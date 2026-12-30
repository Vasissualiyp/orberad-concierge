// The earlier conversations: their list, one of them read only, and deleting.

import { BASE } from './shared.js';
import { button, drawTurn, el, viaOf } from './thread.js';
import { fromTurn } from './turnlogic.js';

const name = (a) => a.title || 'thread';
const when = (a) => (a.started || '').slice(0, 10);

/** One earlier conversation in a sheet of its own; nothing in it can be asked or run. */
async function openThread(ctx, a) {
  const { sdk } = ctx;
  const list = el('div', 'cc-readonly cc-view', el('p', 'field-hint', 'Loading…'));
  const back = button('btn quiet', 'Back', () => openArchiveList(ctx));
  const views = [];
  sdk.ui.sheet(name(a), el('div', 'cc-arch', back, list), {
    wide: true,
    onClose: () => views.forEach((v) => v.destroy()),
  });
  try {
    const thread = await sdk.api.get(`${BASE}/archive/${a.id}`);
    const deps = { ...ctx.turnDeps, retry: undefined, thread: undefined, readOnly: true };
    views.push(...thread.turns.map((t) => drawTurn(fromTurn(t), deps)));
    const summary = thread.summary ? el('p', 'cc-summary', thread.summary) : null;
    list.replaceChildren(...[summary, ...views.map((v) => v.el)].filter(Boolean));
  } catch (error) {
    list.replaceChildren(el('p', 'cc-err', error.message));
  }
}

async function remove(ctx, id, via) {
  try {
    await ctx.sdk.api.post(`${BASE}/archive/${id}/delete`, {}, { via });
  } catch (error) {
    ctx.sdk.ui.toast(error.message, { tone: 'error' });
  }
}

/** @param {{sdk, turnDeps: object, back(): void}} ctx */
export async function openArchiveList(ctx) {
  const { sdk } = ctx;
  const list = el('div', 'cc-archlist', el('p', 'field-hint', 'Loading…'));
  const back = button('btn quiet', 'Back to settings', () => ctx.back());
  sdk.ui.sheet('Earlier conversations', el('div', 'cc-arch', back, list));

  async function paint() {
    let archives;
    try {
      ({ archives } = await sdk.api.get(`${BASE}/archive`));
    } catch (error) {
      list.replaceChildren(el('p', 'cc-err', error.message));
      return;
    }
    if (!archives.length) {
      list.replaceChildren(el('p', 'field-hint', 'No earlier conversations.'));
      return;
    }
    const rows = archives.map((a) => {
      const count = `${a.turns} question${a.turns === 1 ? '' : 's'}`;
      const open = button('btn cc-arow', '', () => void openThread(ctx, a));
      open.append(el('span', '', name(a)), el('span', 'field-hint', `${when(a)} · ${count}`));
      const drop = button(
        'btn quiet',
        'Delete',
        (e) => void remove(ctx, a.id, viaOf(e)).then(paint),
        {
          'aria-label': `Delete ${name(a)}`,
        },
      );
      return el('div', 'cc-arow-line', open, drop);
    });
    const all = button('btn quiet cc-delall', 'Delete all', async (e) => {
      const via = viaOf(e);
      // the confirm lies over the sheet and leaves it there
      const ok = await sdk.ui.confirm({
        title: 'Delete all earlier conversations',
        body: 'They cannot be brought back.',
        confirmLabel: 'Delete all',
        danger: true,
      });
      if (ok) await remove(ctx, 'all', via).then(paint);
    });
    list.replaceChildren(...rows, all);
  }
  await paint();
}
