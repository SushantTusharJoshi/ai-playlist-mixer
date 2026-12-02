// The guest and host pages poll on one shared interval, and the join page uses the server's guest cap.
// Run with `npm test` (node --test, Node 23.6+ strips the types; no extra packages).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { MAX_GUESTS, POLL_INTERVAL_MS } from './room.ts';

const here = dirname(fileURLToPath(import.meta.url));
const appDir = join(here, '..', 'app');
const page = (name: string) => readFileSync(join(appDir, name, '[code]', 'page.tsx'), 'utf8');

test('the poll interval is 1.5 seconds', () => {
  assert.equal(POLL_INTERVAL_MS, 1500);
});

for (const name of ['party', 'host']) {
  test(`/${name}/CODE polls on POLL_INTERVAL_MS, not its own number`, () => {
    const src = page(name);
    assert.match(src, /import \{[^}]*POLL_INTERVAL_MS[^}]*\} from '@\/lib\/room';/);
    assert.match(src, /setInterval\(poll, POLL_INTERVAL_MS\)/);
    assert.doesNotMatch(src, /setInterval\(poll, \d+\)/);
  });
}

test('the guest cap is 9 (10 people with the host) and matches the backend', () => {
  assert.equal(MAX_GUESTS, 9);
  const main = readFileSync(join(here, '..', '..', 'backend', 'app', 'main.py'), 'utf8');
  assert.equal(Number(main.match(/^MAX_GUESTS = (\d+)$/m)?.[1]), MAX_GUESTS);
});

test('the join page greys out Join at MAX_GUESTS, not at a number of its own', () => {
  const src = page('party');
  assert.equal((src.match(/members\.length >= MAX_GUESTS/g) ?? []).length, 2);
  assert.doesNotMatch(src, /members\.length >= \d/);
});
