// Run with `npm test` (node --test, Node 23.6+ strips the types; no extra packages).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const player = readFileSync(join(dirname(fileURLToPath(import.meta.url)), '..', 'app', 'components', 'Player.tsx'), 'utf8');
const body = (name: string) => {
  const i = player.indexOf(`function ${name}(`);
  assert.ok(i >= 0, `${name} exists`);
  return player.slice(i, player.indexOf('\n  }\n', i));
};

test('a tap on Next is sent as a skip', () => {
  assert.match(body('next'), /control\('next', \{[^}]*skipped: true[^}]*\}\)/);
});

test('a track that ends or fails to load is not sent as a skip', () => {
  assert.doesNotMatch(body('advance'), /skipped/);
});
