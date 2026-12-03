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

// Acceptance pass 2026-12-03: the .input font was 14 px, so iOS Safari zoomed in when a guest tapped a field.
// Measured after this change at 375 px in headless Chrome: home, join, guest, host and admin pages all had
// scrollWidth 375, no control under 44 x 44, and every text field at 16 px (see the PR).
const tsxFiles = (() => {
  const out: string[] = [];
  const walk = (d: string) => {
    for (const e of readdirSync(d)) { const p = join(d, e); if (statSync(p).isDirectory()) walk(p); else if (p.endsWith('.tsx')) out.push(p); }
  };
  walk(appDir);
  return out;
})();

test('every text field and select is at least 16 px on a phone, so iOS does not zoom on focus', () => {
  for (const sel of ['.input', 'input', 'select', 'textarea']) {
    assert.ok(px(decls(phone, sel)['font-size']) >= 16, `${sel} font-size in the phone block`);
  }
  let fields = 0;
  for (const f of tsxFiles) {
    const src = readFileSync(f, 'utf8');
    for (const m of src.matchAll(/<(input|select|textarea)\b/g)) {
      const end = m[1] === 'select' ? src.indexOf('>', src.indexOf('}}', m.index) + 1) : src.indexOf('/>', m.index);
      const tag = src.slice(m.index, end);
      if (/type="(range|checkbox|radio|hidden)"/.test(tag)) continue;
      fields++;
      // an inline size beats the stylesheet, so it must be 16 or more too
      for (const s of tag.matchAll(/fontSize:\s*(\d+)/g)) assert.ok(Number(s[1]) >= 16, `${s[0]} on a field in ${f}`);
    }
  }
  assert.ok(fields >= 4, 'found the code, name and both search fields');
});

test('the admin page fits a 375 px phone: wrapping header, one cluster column, shrinking bars, no small controls', () => {
  const admin = readFileSync(join(appDir, 'admin', '[code]', 'page.tsx'), 'utf8');
  // the only controls the stylesheet gives 44 px to; the admin page shows data and has none today
  for (const m of admin.matchAll(/<(button|a|input|select|textarea)\b[^>]*/g)) {
    assert.match(m[0], /className="[^"]*\b(btn|user-chip|player-toggle|input|qr-link)\b/, `${m[0]} needs a 44 px class`);
  }
  assert.match(admin, /className="page-header"/);
  assert.equal(decls(base, '.page-header')['flex-wrap'], 'wrap');
  assert.equal(decls(phone, '.cluster-grid')['grid-template-columns'], '1fr');
  // a score row: fixed label, the bar takes what is left, a fixed score column
  assert.equal(decls(base, '.meter-bar').flex, '1');
  const label = px(decls(base, '.meter-label').width), gap = px(decls(base, '.meter-row').gap);
  const score = Number(admin.match(/color: 'var\(--tx2\)', width: (\d+), textAlign: 'right'/)?.[1]);
  assert.ok(label > 0 && score > 0, 'label and score widths found');
  const container = px(decls(phone, '.container').padding?.split(' ')[1]);
  const card = px(decls(base, '.card').padding?.split(' ').pop());
  assert.ok(label + score + 2 * gap + 40 <= PHONE - 2 * container - 2 * card, 'at least 40 px of bar is left');
  // the formula lines and the leaderboard must wrap or clip, never set the page width
  assert.doesNotMatch(admin, /whiteSpace: '(nowrap|pre)'/);
  assert.match(admin, /className="track-name"/);
});
