// The site names its build commit in <meta name="build-commit">, out of a guest's sight, so a tester can
// prove which commit is live (acceptance pass 2026-12-03). Run with `npm test`.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..', '..');
const require = createRequire(import.meta.url);
const configPath = require.resolve('../next.config.js');

function siteCommit(env: Record<string, string | undefined>): string {
  const saved = { v: process.env.VERCEL_GIT_COMMIT_SHA, b: process.env.BUILD_COMMIT_SHA };
  for (const [k, v] of Object.entries(env)) {
    if (v === undefined) delete process.env[k]; else process.env[k] = v;
  }
  try {
    delete require.cache[configPath];
    return require(configPath).env.SITE_COMMIT;
  } finally {
    if (saved.v === undefined) delete process.env.VERCEL_GIT_COMMIT_SHA; else process.env.VERCEL_GIT_COMMIT_SHA = saved.v;
    if (saved.b === undefined) delete process.env.BUILD_COMMIT_SHA; else process.env.BUILD_COMMIT_SHA = saved.b;
    delete require.cache[configPath];
  }
}

const SHA = '77077e6f0c2b9a1d3e4f5a6b7c8d9e0f1a2b3c4d';

test('the build commit is the short Vercel git sha, else the workflow sha, else unknown', () => {
  assert.equal(siteCommit({ VERCEL_GIT_COMMIT_SHA: SHA, BUILD_COMMIT_SHA: '1111111' }), '77077e6');
  assert.equal(siteCommit({ VERCEL_GIT_COMMIT_SHA: undefined, BUILD_COMMIT_SHA: SHA.toUpperCase() }), '77077e6');
  assert.equal(siteCommit({ VERCEL_GIT_COMMIT_SHA: undefined, BUILD_COMMIT_SHA: undefined }), 'unknown');
  for (const junk of ['', 'main', 'abc12', '<b>x</b>', 'g'.repeat(40), 'a'.repeat(41)]) {
    assert.equal(siteCommit({ VERCEL_GIT_COMMIT_SHA: junk, BUILD_COMMIT_SHA: undefined }), 'unknown', junk);
  }
});

test('the root layout puts the commit in a meta tag only, and the frontend deploy passes the sha', () => {
  const layout = readFileSync(join(here, '..', 'app', 'layout.tsx'), 'utf8');
  assert.match(layout, /other: \{ 'build-commit': process\.env\.SITE_COMMIT \|\| 'unknown' \}/);
  const wf = readFileSync(join(root, '.github', 'workflows', 'deploy-frontend.yml'), 'utf8');
  const build = wf.slice(wf.indexOf('- name: Build'), wf.indexOf('- name: Deploy the prebuilt output'));
  assert.match(build, /BUILD_COMMIT_SHA: \$\{\{ env\.DEPLOY_SHA \}\}/);
  assert.match(build, /vercel build/);
});
