// Energy transitions on the queue (night 2, item 4). Run with `npm test`.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { MAX_ENERGY_JUMP, energyLabel, energyText, energyTransitions } from './energy.ts';

const here = dirname(fileURLToPath(import.meta.url));
const appDir = join(here, '..', 'app');
const page = (name: string) => readFileSync(join(appDir, name, '[code]', 'page.tsx'), 'utf8');

test('each track gets its energy and the step from the track before it in play order', () => {
  const t = energyTransitions([
    { track_id: 'a', energy: 0.4 }, { track_id: 'b', energy: 0.45 }, { track_id: 'c', energy: 0.62 },
    { track_id: 'd', energy: 0.2 }, { track_id: 'e' }, { track_id: 'f', energy: 7 },
  ]);
  assert.deepEqual(t.a, { energy: 40, kind: 'start', big: false });
  assert.deepEqual(t.b, { energy: 45, kind: 'steady', big: false });
  assert.deepEqual(t.c, { energy: 62, kind: 'up', big: false });
  assert.deepEqual(t.d, { energy: 20, kind: 'down', big: true });
  assert.deepEqual(t.e, { energy: 50, kind: 'up', big: false });  // no energy reads as 0.5
  assert.deepEqual(t.f, { energy: 100, kind: 'up', big: true });  // clamped to 1
  assert.deepEqual(energyTransitions([]), {});
});

test('a big jump is the same threshold as the server rerank', () => {
  assert.equal(MAX_ENERGY_JUMP, 0.3);
  const py = readFileSync(join(here, '..', '..', 'backend', 'app', 'agents', 'fairness_agent.py'), 'utf8');
  assert.equal(Number(py.match(/^MAX_ENERGY_JUMP = ([\d.]+)$/m)?.[1]), MAX_ENERGY_JUMP);
  // abs(step) > 0.3, as in Python: 0.8 - 0.5 is a hair over 0.3 there too
  assert.equal(energyTransitions([{ track_id: 'a', energy: 0.5 }, { track_id: 'b', energy: 0.8 }]).b.big, true);
  assert.equal(energyTransitions([{ track_id: 'a', energy: 0.5 }, { track_id: 'b', energy: 0.75 }]).b.big, false);
});

test('the tag reads short, the label says it in words, and neither has a dash', () => {
  const t = energyTransitions([{ track_id: 'a', energy: 0.3 }, { track_id: 'b', energy: 0.72 }]);
  assert.equal(energyText(t.a), 'energy 30');
  assert.equal(energyText(t.b), 'energy 72 ↑');
  assert.equal(energyLabel(t.b), 'Energy 72 of 100, up from the track before, a big jump');
  for (const s of [energyText(t.b), energyLabel(t.a), energyLabel(t.b)]) assert.doesNotMatch(s, /[\u2013\u2014]/);
});

test('guest and host queue rows show the energy tag, from the queue in play order', () => {
  for (const name of ['party', 'host']) {
    const src = page(name);
    assert.match(src, /import \{ energyLabel, energyText, energyTransitions \} from '@\/lib\/energy';/);
    assert.match(src, /const energy = energyTransitions\(queue\);/);  // not the votes-sorted view
    assert.match(src, /\{energy\[item\.track_id\] && <span className=\{`tag\$\{energy\[item\.track_id\]\.big \? ' warn' : ''\}`\} title=\{energyLabel\(energy\[item\.track_id\]\)\} aria-label=\{energyLabel\(energy\[item\.track_id\]\)\}>\{energyText\(energy\[item\.track_id\]\)\}<\/span>\}/);
  }
});

test('the big-jump tag text clears 4.5:1', () => {
  const css = readFileSync(join(appDir, 'globals.css'), 'utf8');
  const rule = css.match(/\.tag\.warn\{background:rgba\((\d+),(\d+),(\d+),([\d.]+)\);color:var\(--or\)\}/);
  assert.ok(rule, '.tag.warn rule');
  const root = Object.fromEntries([...(css.match(/:root\{([^}]*)\}/)?.[1] ?? '').matchAll(/(--[\w-]+):([^;]+)/g)].map(m => [m[1], m[2]]));
  const rgb = (h: string) => [0, 2, 4].map(i => parseInt(h.replace('#', '').slice(i, i + 2), 16));
  const lum = (c: number[]) => {
    const [r, g, b] = c.map(v => v / 255).map(v => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const [r, g, b, a] = rule.slice(1).map(Number);
  for (const surface of ['--bg', '--bg2', '--bg3']) {
    const bg = rgb(root[surface]).map((v, i) => v * (1 - a) + [r, g, b][i] * a);
    const [x, y] = [lum(rgb(root['--or'])), lum(bg)].sort((p, q) => q - p);
    assert.ok((x + 0.05) / (y + 0.05) >= 4.5, `big-jump tag on ${surface}`);
  }
});
