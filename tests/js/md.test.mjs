import test from 'node:test';
import assert from 'node:assert/strict';
import { inline, miniMd } from '../../src/orberad_concierge/static/md.js';

test('miniMd: paragraphs, lists, headings, fences and inline runs', () => {
  const b = miniMd(
    'Log is **long** in `job`.\n\n- disk\n- cache\n\n1. build\n2. test\n\n## Jobs\n\n```\nas **is**\n```\nlast',
  );
  assert.deepEqual(
    b.map((x) => x.t),
    ['p', 'ul', 'ol', 'h', 'pre', 'p'],
  );
  assert.deepEqual(b[0].inl, [
    { k: 't', v: 'Log is ' },
    { k: 'b', v: 'long' },
    { k: 't', v: ' in ' },
    { k: 'c', v: 'job' },
    { k: 't', v: '.' },
  ]);
  assert.equal(b[1].items.length, 2);
  assert.equal(b[2].items[1][0].v, 'test');
  assert.equal(b[3].inl[0].v, 'Jobs');
  assert.equal(b[4].text, 'as **is**');
  assert.deepEqual(miniMd(''), []);
  assert.equal(miniMd('a\nb')[0].inl[0].v, 'a\nb', 'soft line breaks stay in the paragraph');
});

test('markup and links stay plain text', () => {
  for (const text of [
    '<b>x</b> [a](http://example.com)',
    '<img src=x onerror=alert(1)>',
    '[x](javascript:alert(1))',
  ]) {
    assert.deepEqual(miniMd(text)[0].inl, [{ k: 't', v: text }]);
    assert.deepEqual(inline(text), [{ k: 't', v: text }]);
  }
});

test('an unclosed fence keeps its lines', () => {
  assert.deepEqual(miniMd('```\n<x>'), [{ t: 'pre', text: '<x>' }]);
});
