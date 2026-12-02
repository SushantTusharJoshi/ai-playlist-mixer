// Private pages stay out of search engines: party, host and admin (acceptance pass 2026-12-02 found
// /admin/CODE with neither the meta tag nor the header).
// Run with `npm test` (node --test, Node 23.6+ strips the types; no extra packages).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const appDir = join(here, '..', 'app');
const nextConfig = createRequire(import.meta.url)('../next.config.js');

for (const page of ['party', 'host', 'admin']) {
  test(`/${page}/CODE sends noindex in a meta tag and an X-Robots-Tag header`, async () => {
    const layout = join(appDir, page, '[code]', 'layout.tsx');
    assert.ok(existsSync(layout), `${page} has a layout`);
    assert.match(readFileSync(layout, 'utf8'), /robots: \{ index: false, follow: false \}/);
    const rules = await nextConfig.headers();
    const rule = rules.find((r: any) => r.source === `/${page}/:path*`);
    assert.ok(rule, `header rule for /${page}`);
    assert.deepEqual(rule.headers, [{ key: 'X-Robots-Tag', value: 'noindex, nofollow' }]);
  });
}
