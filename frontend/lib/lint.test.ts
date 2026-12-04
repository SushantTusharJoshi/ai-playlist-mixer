// CI lints the frontend for real (review of PR #42: `npx next lint || true` was a no-op once Next 16 dropped
// `next lint`). Run with `npm test` after `npm ci`.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const frontend = join(dirname(fileURLToPath(import.meta.url)), '..');
const root = join(frontend, '..');

function eslintOn(source: string) {
  // The file name decides which rules apply; nothing is written to disk.
  return spawnSync(join(frontend, 'node_modules', '.bin', 'eslint'), ['--stdin', '--stdin-filename', 'app/lint-probe.tsx'],
    { cwd: frontend, input: source, encoding: 'utf8' });
}

test('the CI lint job runs eslint through npm run lint and nothing hides a failure', () => {
  const ci = readFileSync(join(root, '.github', 'workflows', 'ci.yml'), 'utf8');
  const job = ci.slice(ci.indexOf('lint-frontend:'), ci.indexOf('build-frontend:'));
  assert.match(job, /- run: npm run lint\n/);
  assert.doesNotMatch(job, /next lint|\|\| *true|continue-on-error/);
  const pkg = JSON.parse(readFileSync(join(frontend, 'package.json'), 'utf8'));
  assert.equal(pkg.scripts.lint, 'eslint .');
});

test('eslint fails on a lint error and passes clean code', () => {
  const bad = eslintOn("import { useEffect } from 'react';\nexport default function P({ on }: { on: boolean }) {\n"
    + "  if (on) useEffect(() => {}, []);\n  return null;\n}\n");
  assert.equal(bad.status, 1, bad.stdout + bad.stderr);
  assert.match(bad.stdout, /react-hooks\/rules-of-hooks/);
  const good = eslintOn("export default function P() {\n  return null;\n}\n");
  assert.equal(good.status, 0, good.stdout + good.stderr);
});
