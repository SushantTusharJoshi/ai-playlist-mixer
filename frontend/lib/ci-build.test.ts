// The CI build must never point the app at production (review of PR #41). Run with `npm test`.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..');

test('the CI frontend build sets NEXT_PUBLIC_API_BASE, the variable api.ts reads, to a local address', () => {
  const api = readFileSync(join(root, 'frontend', 'lib', 'api.ts'), 'utf8');
  assert.match(api, /process\.env\.NEXT_PUBLIC_API_BASE/);
  const ci = readFileSync(join(root, '.github', 'workflows', 'ci.yml'), 'utf8');
  const build = ci.slice(ci.indexOf('build-frontend:'), ci.indexOf('test-frontend:'));
  assert.match(build, /NEXT_PUBLIC_API_BASE: http:\/\/localhost:\d+/);
  assert.doesNotMatch(build, /NEXT_PUBLIC_API_URL|railway\.app/);
});
