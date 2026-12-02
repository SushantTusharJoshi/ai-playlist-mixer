// Run with `npm test` (node --test, Node 23.6+ strips the types; no extra packages).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { cleanUtmValue, hasUtm, loadUtm, rememberUtm, utmFromSearch } from './utm.ts';

const appDir = join(dirname(fileURLToPath(import.meta.url)), '..', 'app');

// A tiny sessionStorage for node.
const store = new Map<string, string>();
(globalThis as any).sessionStorage = {
  getItem: (k: string) => store.get(k) ?? null,
  setItem: (k: string, v: string) => { store.set(k, v); },
};

test('the three tags are read from a query string, lower-cased, and other keys ignored', () => {
  assert.deepEqual(utmFromSearch('?utm_source=Flyer&utm_medium=qr&utm_campaign=spring_2026&ref=x&utm_term=a'),
    { source: 'flyer', medium: 'qr', campaign: 'spring_2026' });
  assert.deepEqual(utmFromSearch(''), {});
  assert.equal(hasUtm(utmFromSearch('?utm_medium=email')), true);
  assert.equal(hasUtm(utmFromSearch('?name=Ann')), false);
});

test('values are bounded to 64 characters and safe characters only', () => {
  assert.equal(cleanUtmValue('a'.repeat(64)), 'a'.repeat(64));
  assert.equal(cleanUtmValue('a'.repeat(65)), undefined);
  for (const bad of ['ann@example.com', '<script>', 'a b', 'x|y', 'café', '', '   ']) {
    assert.equal(cleanUtmValue(bad), undefined, bad);
  }
  assert.equal(cleanUtmValue(' News-Letter.v2 '), 'news-letter.v2');
});

test('tags from the landing page survive to the join, and a new tagged link replaces them', () => {
  store.clear();
  assert.equal(loadUtm(), null);
  rememberUtm('?utm_source=poster');
  rememberUtm('');  // the join page opened without tags keeps the landing page's
  assert.deepEqual(loadUtm(), { source: 'poster' });
  rememberUtm('?utm_source=newsletter&utm_campaign=dec');
  assert.deepEqual(loadUtm(), { source: 'newsletter', campaign: 'dec' });
  store.set('utm', JSON.stringify({ source: 'ok', medium: '<b>', name: 'Ann' }));  // edited storage is cleaned
  assert.deepEqual(loadUtm(), { source: 'ok' });
});

test('the landing and join pages capture the tags and the join sends only them', () => {
  const landing = readFileSync(join(appDir, 'page.tsx'), 'utf8');
  const guest = readFileSync(join(appDir, 'party', '[code]', 'page.tsx'), 'utf8');
  assert.match(landing, /rememberUtm\(window\.location\.search\)/);
  assert.match(guest, /rememberUtm\(window\.location\.search\)/);
  assert.match(guest, /JSON\.stringify\(\{ display_name: userName\.trim\(\), genre: selGenre, utm: loadUtm\(\) \}\)/);
});
