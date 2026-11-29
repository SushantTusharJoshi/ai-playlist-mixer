// Run with `npm test` (node --test, Node 23.6+ strips the types; no extra packages).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { errorMessage } from './errors.ts';

const FALLBACK = 'Could not create a party. Check your connection and try again.';

test('the party limit reply shows its own message', () => {
  const err = new Error(JSON.stringify({ detail: 'Too many live parties, try again later' }));
  assert.equal(errorMessage(err, FALLBACK), 'Too many live parties, try again later');
});

test('a network failure or a body without a text detail gets the fallback', () => {
  assert.equal(errorMessage(new TypeError('Failed to fetch'), FALLBACK), FALLBACK);
  assert.equal(errorMessage(new Error('<html>Bad Gateway</html>'), FALLBACK), FALLBACK);
  assert.equal(errorMessage(new Error(JSON.stringify({ detail: [{ msg: 'x' }] })), FALLBACK), FALLBACK);
  assert.equal(errorMessage('not an error', FALLBACK), FALLBACK);
});
