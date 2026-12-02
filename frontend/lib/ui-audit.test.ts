// Guards for the Hallmark UX fixes (PM-N6, docs/ux-audit-2026-11-28.md).
// Run with `npm test`. Reads globals.css and the page sources; no browser needed.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const appDir = join(dirname(fileURLToPath(import.meta.url)), '..', 'app');
const css = readFileSync(join(appDir, 'globals.css'), 'utf8');

// Tokens from the :root block, resolved one level of var() deep.
const tokens: Record<string, string> = {};
for (const m of (css.match(/:root\{([^}]*)\}/)?.[1] ?? '').matchAll(/(--[\w-]+):([^;]+)/g)) tokens[m[1]] = m[2].trim();
const tok = (name: string): string => {
  const v = tokens[name];
  assert.ok(v, `token ${name} is defined in :root`);
  const ref = v.match(/^var\((--[\w-]+)\)$/);
  return ref ? tok(ref[1]) : v;
};

// WCAG 2 relative luminance and contrast ratio for #rgb / #rrggbb.
function luminance(hex: string): number {
  let h = hex.replace('#', '');
  if (h.length === 3) h = [...h].map(c => c + c).join('');
  const [r, g, b] = [0, 2, 4].map(i => parseInt(h.slice(i, i + 2), 16) / 255)
    .map(c => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function contrast(a: string, b: string): number {
  const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
}
const rule = (selector: string): string => {
  const i = css.indexOf(`${selector}{`);
  assert.ok(i >= 0, `rule ${selector} exists`);
  return css.slice(i, css.indexOf('}', i));
};

test('text on filled buttons clears 4.5:1 (Create a Party, play button, Connect Spotify)', () => {
  assert.ok(contrast(tok('--on-ac'), tok('--ac-fill')) >= 4.5);
  assert.ok(contrast(tok('--on-ac'), tok('--ac-fill-hover')) >= 4.5);
  assert.ok(contrast(tok('--on-spotify'), tok('--spotify')) >= 4.5);
  assert.match(rule('.btn-primary'), /background:var\(--ac-fill\);color:var\(--on-ac\)/);
  assert.match(rule('.player-btn.main'), /background:var\(--ac-fill\);color:var\(--on-ac\)/);
  assert.match(rule('.btn-spotify'), /color:var\(--on-spotify\)/);
});

test('secondary text and genre chips clear 4.5:1 on every surface', () => {
  for (const bg of ['--bg', '--bg2', '--bg3']) assert.ok(contrast(tok('--tx2'), tok(bg)) >= 4.5, `--tx2 on ${bg}`);
  assert.ok(contrast(tok('--ac2'), tok('--bg2')) >= 4.5, 'active chip text');
  // Before the fix the chip set no colour, so its label fell back to black (1.23:1).
  assert.match(rule('.user-chip'), /color:var\(--tx2\)/);
});

test('field edges clear 3:1 against the page and the card', () => {
  for (const bg of ['--bg', '--bg2']) assert.ok(contrast(tok('--bdr-field'), tok(bg)) >= 3, `field edge on ${bg}`);
  assert.match(rule('.input'), /border:1px solid var\(--bdr-field\)/);
});

test('every control shows a keyboard focus ring at 3:1 or better', () => {
  assert.match(css, /:where\([^)]*button[^)]*\):focus-visible\{outline:2px solid var\(--focus\)/);
  assert.doesNotMatch(rule('.input'), /outline:none/);
  assert.ok(contrast(tok('--focus'), tok('--bg')) >= 3);
  assert.ok(contrast(tok('--focus'), tok('--bg2')) >= 3);
});

test('pages use SVG icons, not emoji glyphs', () => {
  const files: string[] = [];
  const walk = (d: string) => {
    for (const e of readdirSync(d)) {
      const p = join(d, e);
      if (statSync(p).isDirectory()) walk(p); else if (p.endsWith('.tsx')) files.push(p);
    }
  };
  walk(appDir);
  assert.ok(files.length >= 5);
  for (const f of files) {
    const src = readFileSync(f, 'utf8').replace(/\/\/.*$/gm, '');
    assert.doesNotMatch(src, /\p{Extended_Pictographic}/u, `${f} has an emoji glyph`);
  }
});

// House rule: no em dashes in UI text. The admin page title had one until 2026-12-02.
test('pages and components have no em dash', () => {
  const files: string[] = [];
  const walk = (d: string) => {
    for (const e of readdirSync(d)) {
      const p = join(d, e);
      if (statSync(p).isDirectory()) walk(p); else if (/\.(tsx|ts|css)$/.test(p)) files.push(p);
    }
  };
  walk(appDir);
  assert.ok(files.length >= 5);
  for (const f of files) assert.doesNotMatch(readFileSync(f, 'utf8'), /\u2014|&mdash;/, `${f} has an em dash`);
});
