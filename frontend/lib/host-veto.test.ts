// Run with `npm test` (node --test, Node 23.6+ strips the types; no extra packages).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const appDir = join(dirname(fileURLToPath(import.meta.url)), '..', 'app');
const host = readFileSync(join(appDir, 'host', '[code]', 'page.tsx'), 'utf8');
const guest = readFileSync(join(appDir, 'party', '[code]', 'page.tsx'), 'utf8');

test('the host page has a Veto button on queued tracks, for the host only, not on the playing track', () => {
  assert.match(host, /\{isHost && !isPlaying && <button[^\n]*onClick=\{\(\) => veto\(item\.track_id, item\.name\)\}[^\n]*aria-label=\{`Veto \$\{item\.name\}`\}/);
});

test('a veto asks first, sends the host key, and shows the queue with the replacement', () => {
  const i = host.indexOf('async function veto(');
  assert.ok(i >= 0);
  const fn = host.slice(i, host.indexOf('\n', i));
  assert.match(fn, /window\.confirm\(/);
  assert.match(fn, /api\(`\/party\/\$\{code\}\/veto`, \{ method: 'POST', headers: hostHeaders\(code\)/);
  assert.match(fn, /setQueue\(d\.queue\)/);
});

test('guests have no veto control', () => {
  assert.doesNotMatch(guest, /veto/i);
});

import { vetoErrorMessage } from './errors.ts';

const fail = (detail: string) => new Error(JSON.stringify({ detail }));

test('a refused veto tells the host why (409, 404, 403), and anything else gets a short fallback', () => {
  assert.equal(vetoErrorMessage(fail('This track is playing: press Next to skip it')), 'This track is playing: press Next to skip it');
  assert.equal(vetoErrorMessage(fail('Veto limit reached (200 per party)')), 'Veto limit reached (200 per party)');
  assert.equal(vetoErrorMessage(fail('Track is not in the queue')), 'That track already left the queue');
  assert.equal(vetoErrorMessage(fail('Host key required')), 'Only the device that created this party can veto');
  assert.equal(vetoErrorMessage(new Error('')), 'Could not veto this track. Try again.');
});

test('the host page shows the veto error instead of swallowing it', () => {
  const i = host.indexOf('async function veto(');
  const fn = host.slice(i, host.indexOf('\n', i));
  assert.match(fn, /catch \(e\) \{ setVetoMsg\(vetoErrorMessage\(e\)\)/);
  assert.match(host, /\{vetoMsg && <p role="alert"[^>]*>\{vetoMsg\}<\/p>\}/);
});
