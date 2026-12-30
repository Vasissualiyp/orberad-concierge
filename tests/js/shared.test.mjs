import test from 'node:test';
import assert from 'node:assert/strict';
import { createService, runHooks, shared } from '../../src/orberad_concierge/static/shared.js';

test('send hooks run in order; one that throws or is late stops the send and is dropped', async () => {
  const seen = [];
  const hooks = new Set([async () => seen.push(1), () => seen.push(2)]);
  assert.equal(await runHooks(hooks), true);
  assert.deepEqual(seen, [1, 2]);
  const bad = () => {
    throw new Error('no');
  };
  hooks.add(bad);
  const warn = console.warn;
  console.warn = () => {};
  try {
    assert.equal(await runHooks(hooks), false);
    assert.equal(hooks.has(bad), false);
    const late = () => new Promise(() => {});
    hooks.add(late);
    assert.equal(await runHooks(hooks, 20), false);
    assert.equal(hooks.has(late), false);
  } finally {
    console.warn = warn;
  }
});

test('the open plans are read from the server and counted by their ticked rows', async () => {
  const plans = {
    'cp-1': { id: 'cp-1', title: 'Tidy up', state: 'proposed', rows: [{ include: true }, {}] },
    'cp-2': { id: 'cp-2', title: 'Too late', state: 'expired', rows: [{ include: true }] },
  };
  const asked = [];
  const get = async (path) => {
    asked.push(path);
    return path.endsWith('/state') ? { plans_open: Object.keys(plans) } : plans[path.slice(-4)];
  };
  const service = createService({ api: { get } });
  assert.deepEqual(await service.openPlans(), [{ id: 'cp-1', title: 'Tidy up', agents: 1 }]);
  assert.equal(asked.length, 3);
});

test('without an open view nothing is stopped, promoted or confirmed', () => {
  assert.deepEqual(shared.views, []);
  const service = createService({});
  assert.equal(service.stop(), undefined);
  assert.equal(service.promoted(), false);
  assert.equal(service.openConfirm(), null);
});
