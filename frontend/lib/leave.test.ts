// A guest can leave the party (night 2, item 3): the seat is freed, the key stops working, and the
// guest's votes and added songs stay. Run with `npm test` (node --test, Node 23.6+ strips the types).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { leaveParty, loadUserKey, saveUserKey } from './guest-session.ts';
import { LEFT_SHOWN, leftGuests } from './room.ts';

const appDir = join(dirname(fileURLToPath(import.meta.url)), '..', 'app');
const guest = readFileSync(join(appDir, 'party', '[code]', 'page.tsx'), 'utf8');
const host = readFileSync(join(appDir, 'host', '[code]', 'page.tsx'), 'utf8');

const store = new Map<string, string>();
(globalThis as any).localStorage = {
  getItem: (k: string) => store.get(k) ?? null,
  setItem: (k: string, v: string) => { store.set(k, v); },
  removeItem: (k: string) => { store.delete(k); },
};
const failWith = (status: number) => async () => { throw Object.assign(new Error('{"detail":"x"}'), { status }); };

test('leaving posts the seat key to /leave and forgets the stored key', async () => {
  store.clear();
  saveUserKey('ABC123', 'key-zoe');
  const calls: [string, RequestInit | undefined][] = [];
  const r = await leaveParty('ABC123', 'key-zoe', async (path, opts) => { calls.push([path, opts]); return { left: true }; });
  assert.equal(r, 'left');
  assert.deepEqual(calls, [['/party/ABC123/leave', { method: 'POST', headers: { 'X-User-Key': 'key-zoe' } }]]);
  assert.equal(loadUserKey('ABC123'), '');
});

test('a key or party the server no longer knows counts as left; no answer keeps the key', async () => {
  for (const status of [401, 404]) {
    store.clear(); saveUserKey('ABC123', 'key-zoe');
    assert.equal(await leaveParty('ABC123', 'key-zoe', failWith(status)), 'left');
    assert.equal(loadUserKey('ABC123'), '');
  }
  for (const call of [failWith(502), failWith(500), async () => { throw new TypeError('Failed to fetch'); }]) {
    store.clear(); saveUserKey('ABC123', 'key-zoe');
    assert.equal(await leaveParty('ABC123', 'key-zoe', call), 'offline');
    assert.equal(loadUserKey('ABC123'), 'key-zoe');
  }
});

test('the guest page asks on the page itself before leaving, never with a native dialog', () => {
  assert.doesNotMatch(guest, /confirm\(|alert\(|prompt\(/);
  assert.match(guest, /onClick=\{\(\) => setLeaveStep\('confirm'\)\}>Leave<\/button>/);
  assert.match(guest, /\{leaveStep !== 'idle' && \(\n\s*<div className="card" role="alertdialog"/);
  assert.match(guest, /<button className="btn btn-primary" onClick=\{leave\}[^>]*>\{leaveStep === 'leaving' \? 'Leaving\.\.\.' : 'Yes, leave'\}<\/button>/);
  assert.match(guest, /onClick=\{\(\) => setLeaveStep\('idle'\)\}[^>]*>Stay<\/button>/);
  const i = guest.indexOf('async function leave(');
  const fn = guest.slice(i, guest.indexOf('\n  }\n', i));
  assert.match(fn, /const r = await leaveParty\(code, userKey, api\);/);
  assert.match(fn, /if \(r === 'left'\) \{\n\s*setUserId\(''\); setUserKey\(''\);/);
  assert.match(fn, /else setLeaveMsg\(/);
});

test('the host page lists who left, read from the leave records when the members change', () => {
  const log = [
    { action: 'leave', track_id: '', name: 'Zoe Hart', by: 'user-1', at: 2 },
    null, { action: 'leave', name: 5 }, 'x', { action: 'veto', name: 'Levitating', by: 'host', at: 1 },
  ];
  assert.deepEqual(leftGuests(log), [{ id: 'user-1', name: 'Zoe Hart', at: 2 }]);
  for (const junk of [undefined, null, {}, 'x']) assert.deepEqual(leftGuests(junk), []);
  assert.match(host, /useEffect\(\(\) => \{ api\(`\/party\/\$\{code\}`\)\.then\(d => setLeft\(leftGuests\(d\.left_log, d\.members\)\)\)\.catch\(\(\) => \{\}\); \}, \[code, memberIds\]\);/);
  assert.match(host, /\{left\.length > 0 && <p[^>]*>Left the party: \{left\.map\(g => g\.name\)\.join\(', '\)\}<\/p>\}/);
  const p = host.indexOf('const poll = useCallback(');
  assert.doesNotMatch(host.slice(p, host.indexOf('}, [code]);', p)), /left_log/);  // not on every poll
});

// Review of PR #41, should fix 2: the line listed every leave record.
test('the left list has one line per guest, skips names in the party again, and is capped', () => {
  const log = [
    { action: 'leave', name: 'Ann', by: 'u1', at: 1 }, { action: 'leave', name: 'Bo', by: 'u2', at: 2 },
    { action: 'leave', name: 'Ann', by: 'u1', at: 3 }, { action: 'leave', name: 'Cy', by: 'u3', at: 4 },
  ];
  assert.deepEqual(leftGuests(log, [{ id: 'u9', display_name: 'Cy' }]).map(g => g.name), ['Bo', 'Ann']);
  const many = Array.from({ length: 60 }, (_, i) => ({ action: 'leave', name: `G${i}`, by: `u${i}`, at: i }));
  const shown = leftGuests(many, []);
  assert.equal(shown.length, LEFT_SHOWN);
  assert.equal(LEFT_SHOWN, 20);
  assert.equal(shown.at(-1)?.name, 'G59');  // the latest ones
});
