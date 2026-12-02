// The join page says genre is optional, and the server now agrees (acceptance pass 2026-12-02, Fix 2).
// Run with `npm test` (node --test, Node 23.6+ strips the types; no extra packages).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { joinErrorMessage } from './errors.ts';

const appDir = join(dirname(fileURLToPath(import.meta.url)), '..', 'app');
const guest = readFileSync(join(appDir, 'party', '[code]', 'page.tsx'), 'utf8');
const fail = (detail: unknown) => new Error(JSON.stringify({ detail }));

test('a refused join reads as a plain sentence, never the raw reply', () => {
  assert.equal(joinErrorMessage(fail('Party is full (9 guests plus the host, 10 people)')), 'Party is full (9 guests plus the host, 10 people)');
  assert.equal(joinErrorMessage(fail('Enter a name')), 'Enter a name');
  assert.equal(joinErrorMessage(fail("Pick from: ['pop', 'hip hop']")), 'Pick a genre from the list, or leave it blank.');
  assert.equal(joinErrorMessage(fail('Party not found')), 'This party has ended or the code is wrong. Check the link with the host.');
  // a 422 carries a list, a network failure has no body: both get the fallback
  const fallback = 'Could not join. Check your connection and try again.';
  assert.equal(joinErrorMessage(fail([{ loc: ['body', 'genre'], msg: 'Field required' }])), fallback);
  assert.equal(joinErrorMessage(new TypeError('Failed to fetch')), fallback);
  for (const e of [fail('x'), fail([{ msg: 'y' }]), new Error('<html>Bad Gateway</html>')]) {
    assert.doesNotMatch(joinErrorMessage(e), /[{}[\]<>]/);
  }
});

test('the join page shows the message on the page instead of alerting the raw reply', () => {
  assert.doesNotMatch(guest, /alert\(/);
  assert.match(guest, /catch \(e\) \{ setJoinMsg\(joinErrorMessage\(e\)\); \}/);
  assert.match(guest, /\{joinMsg && <p role="alert"[^>]*>\{joinMsg\}<\/p>\}/);
});

test('genre stays optional: no pick sends an empty genre, which the server now accepts', () => {
  assert.match(guest, /Pick a genre \(optional\)/);
  assert.match(guest, /onClick=\{\(\) => setSelGenre\(selGenre === g \? '' : g\)\}/);
  assert.match(guest, /genre: selGenre/);
});
