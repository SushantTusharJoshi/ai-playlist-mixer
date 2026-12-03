// Phone layout (night 2, item 5): guest and host pages at 375 px wide have no horizontal scroll and
// 44 px touch targets. Like ui-audit.test.ts, this reads globals.css and the page sources (no browser).
// The same pages were measured at 375 px in headless Chrome once, by hand: see the PR for the numbers.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const appDir = join(dirname(fileURLToPath(import.meta.url)), '..', 'app');
const css = readFileSync(join(appDir, 'globals.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');  // without comments
const PHONE = 375, GUTTER = 16, TARGET = 44;

// The phone block: @media(max-width:640px){ ... } (the only media query in the stylesheet).
const phoneStart = css.indexOf('@media(max-width:640px){');
const phone = (() => {
  assert.ok(phoneStart >= 0, 'the phone media query exists');
  let depth = 0;
  for (let i = phoneStart; i < css.length; i++) {
    if (css[i] === '{') depth++;
    if (css[i] === '}' && --depth === 0) return css.slice(phoneStart, i + 1);
  }
  throw new Error('unclosed media query');
})();
// Declarations for a selector inside a block, merged over every rule that lists it.
function decls(block: string, selector: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const m of block.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    if (!m[1].split(',').map(s => s.trim()).includes(selector)) continue;
    for (const d of m[2].split(';')) { const [k, v] = d.split(':'); if (k && v) out[k.trim()] = v.trim(); }
  }
  return out;
}
const px = (v: string | undefined) => (v && /^\d+px$/.test(v) ? parseInt(v, 10) : 0);
const base = css.slice(0, phoneStart) + css.slice(phoneStart + phone.length);

test('every kind of control is at least 44 px tall on a phone', () => {
  for (const sel of ['.btn', '.user-chip', '.player-toggle', '.input']) {
    assert.ok(px(decls(phone, sel)['min-height']) >= TARGET, `${sel} min-height`);
  }
  assert.ok(px(decls(phone, '.btn')['min-width']) >= TARGET, '.btn min-width');
  for (const sel of ['.btn-vote', '.player-btn']) {
    assert.ok(px(decls(phone, sel).width) >= TARGET && px(decls(phone, sel).height) >= TARGET, `${sel} 44 x 44`);
  }
  assert.ok(px(decls(base, '.player-btn.main').width) >= TARGET && px(decls(base, '.player-btn.main').height) >= TARGET);
  assert.ok(px(decls(phone, '.player-seek').height) >= TARGET, 'the seek bar');
  assert.ok(px(decls(phone, '.qr-link')['min-height']) >= TARGET, 'the join link under the QR code');
  assert.match(readFileSync(join(appDir, 'components', 'JoinQr.tsx'), 'utf8'), /<a href=\{url\} className="qr-link"/);
});

test('rows wrap and long names break on a phone instead of widening the page', () => {
  assert.equal(decls(phone, '.track-row')['flex-wrap'], 'wrap');
  assert.match(decls(phone, '.track-info').flex ?? '', /^1 1 \d+px$/);
  for (const sel of ['.tag', '.user-chip']) {
    assert.equal(decls(phone, sel)['max-width'], '100%', `${sel} max-width`);
    assert.equal(decls(phone, sel)['overflow-wrap'], 'anywhere', `${sel} overflow-wrap`);
  }
  for (const sel of ['.page-header', '.track-meta', '.player-controls']) {
    assert.equal(decls(base, sel)['flex-wrap'], 'wrap', `${sel} wraps`);
  }
  assert.equal(decls(base, '.track-name')['text-overflow'], 'ellipsis');
});

test('nothing has a fixed width wider than a 375 px phone minus its gutters', () => {
  for (const m of css.matchAll(/(?<![-\w])(width|min-width):(\d+)px/g)) {
    assert.ok(Number(m[2]) <= PHONE - 2 * GUTTER, `${m[0]} in globals.css`);
  }
  const files: string[] = [];
  const walk = (d: string) => {
    for (const e of readdirSync(d)) { const p = join(d, e); if (statSync(p).isDirectory()) walk(p); else if (p.endsWith('.tsx')) files.push(p); }
  };
  walk(appDir);
  assert.ok(files.length >= 5);
  for (const f of files) {
    const src = readFileSync(f, 'utf8');
    for (const m of src.matchAll(/(?<![A-Za-z])(width|minWidth):\s*(\d+)/g)) {
      assert.ok(Number(m[2]) <= PHONE - 2 * GUTTER, `${m[0]} in ${f}`);
    }
    // a line that must not wrap has to clip, or it pushes the page wider
    for (const m of src.matchAll(/style=\{\{([^}]*whiteSpace: 'nowrap'[^}]*)\}\}/g)) {
      assert.match(m[1], /overflow: 'hidden'/, `nowrap without overflow hidden in ${f}`);
    }
  }
});

test('the page leaves room under the content for the player bar on a phone', () => {
  const bottom = px(decls(phone, '.container')['padding-bottom']);
  assert.ok(bottom >= 200, 'measured: the player bar is about 178 px tall at 375 px');
  assert.ok(px(decls(phone, '.player-video').bottom) >= 200, 'the video box sits above the bar');
});
