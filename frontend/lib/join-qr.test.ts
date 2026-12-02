// Run with `npm test` (node --test, Node 23.6+ strips the types; no extra packages).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { joinUrl, qrSvg, svgDataUrl } from './join-qr.ts';
import type { QrMatrix } from './join-qr.ts';

const appDir = join(dirname(fileURLToPath(import.meta.url)), '..', 'app');
const read = (p: string) => readFileSync(join(appDir, p), 'utf8');

// A 2x2 matrix with the two diagonal modules dark.
const diagonal: QrMatrix = { getModuleCount: () => 2, isDark: (r, c) => r === c };

test('the join link is the guest page for this code, with or without a trailing slash', () => {
  assert.equal(joinUrl('https://mixer.example', 'ABC123'), 'https://mixer.example/party/ABC123');
  assert.equal(joinUrl('https://mixer.example/', 'ABC123'), 'https://mixer.example/party/ABC123');
  assert.equal(joinUrl('http://localhost:3000', 'A B'), 'http://localhost:3000/party/A%20B');
});

test('the QR svg draws one square per dark module inside a white quiet zone', () => {
  const svg = qrSvg(diagonal, 4);
  assert.match(svg, /viewBox="0 0 10 10"/);  // 2 modules + 4 on each side
  assert.match(svg, /<rect width="10" height="10" fill="#fff"\/>/);
  assert.match(svg, /<path d="M4 4h1v1h-1zM5 5h1v1h-1z" fill="#000"\/>/);
});

test('the image source is a local data URL that decodes back to the same svg', () => {
  const svg = qrSvg(diagonal);
  const url = svgDataUrl(svg);
  assert.ok(url.startsWith('data:image/svg+xml;charset=utf-8,'));
  assert.equal(decodeURIComponent(url.slice(url.indexOf(',') + 1)), svg);
});

test('the QR is built in the browser, has alt text, and the link stays visible as text', () => {
  const qr = read('components/JoinQr.tsx');
  assert.match(qr, /from 'qrcode-generator'/);
  assert.doesNotMatch(qr, /https?:\/\/(?!www\.w3\.org)/, 'no external QR service URL');
  assert.match(qr, /<img src=\{src\}[^>]*alt=\{`QR code that opens the join link for party \$\{code\}`\}/);
  assert.match(qr, /<a href=\{url\}[^>]*>\{url\}<\/a>/);
  assert.doesNotMatch(qr, /dangerouslySetInnerHTML/);
});

test('the host page shows the QR next to Share Link, for the same link it copies', () => {
  const host = read('host/[code]/page.tsx');
  assert.match(host, /navigator\.clipboard\.writeText\(joinUrl\(window\.location\.origin, code\)\)/);
  assert.match(host, /'Share Link'\}<\/button>\s*<button[^\n]*aria-expanded=\{showQr\}/);
  assert.match(host, /<JoinQr url=\{joinUrl\(origin, code\)\} code=\{code\} \/>/);
});
