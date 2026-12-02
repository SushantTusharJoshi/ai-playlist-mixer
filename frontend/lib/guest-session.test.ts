// A guest who reloads or comes back keeps their seat (acceptance pass 2026-12-02, Fix 1).
// Run with `npm test` (node --test, Node 23.6+ strips the types; no extra packages).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { forgetUserKey, loadUserKey, restoreGuest, saveUserKey } from './guest-session.ts';
import { api } from './api.ts';

const appDir = join(dirname(fileURLToPath(import.meta.url)), '..', 'app');
const guest = readFileSync(join(appDir, 'party', '[code]', 'page.tsx'), 'utf8');

// A tiny localStorage for node; `blocked` makes every call throw, as in a private window.
const store = new Map<string, string>();
let blocked = false;
const guard = () => { if (blocked) throw new Error('SecurityError'); };
(globalThis as any).localStorage = {
  getItem: (k: string) => { guard(); return store.get(k) ?? null; },
  setItem: (k: string, v: string) => { guard(); store.set(k, v); },
  removeItem: (k: string) => { guard(); store.delete(k); },
};

const failWith = (status: number, detail: string) => async () => {
  throw Object.assign(new Error(JSON.stringify({ detail })), { status });
};

test('a stored key comes back as the same seat, checked with the server by the key alone', async () => {
  store.clear(); blocked = false;
  saveUserKey('ABC123', 'key-zoe');
  const calls: [string, RequestInit | undefined][] = [];
  const me = async (path: string, opts?: RequestInit) => {
    calls.push([path, opts]);
    return { user_id: 'user-1', display_name: 'Zoe Hart', genre: 'jazz' };
  };
  assert.deepEqual(await restoreGuest('ABC123', me), { userId: 'user-1', userKey: 'key-zoe', name: 'Zoe Hart' });
  assert.deepEqual(calls, [['/party/ABC123/me', { headers: { 'X-User-Key': 'key-zoe' } }]]);
  assert.equal(loadUserKey('ABC123'), 'key-zoe');
});

test('no stored key means join as a new guest, without asking the server', async () => {
  store.clear(); blocked = false;
  let called = false;
  assert.equal(await restoreGuest('ABC123', async () => { called = true; }), 'none');
  assert.equal(called, false);
});

test('keys are kept per party', async () => {
  store.clear(); blocked = false;
  saveUserKey('AAAAAA', 'key-a');
  assert.equal(loadUserKey('BBBBBB'), '');
  assert.equal(await restoreGuest('BBBBBB', async () => assert.fail('no key for this party')), 'none');
});

test('a key the server no longer knows (401) or a party that is gone (404) is dropped', async () => {
  for (const [status, detail] of [[401, 'Join the party first'], [404, 'Party not found']] as const) {
    store.clear(); blocked = false;
    saveUserKey('ABC123', 'old-key');
    assert.equal(await restoreGuest('ABC123', failWith(status, detail)), 'none');
    assert.equal(loadUserKey('ABC123'), '');
  }
});

test('no answer (network down, 502 during a deploy) keeps the key for the next try', async () => {
  for (const call of [async () => { throw new TypeError('Failed to fetch'); }, failWith(502, 'Bad Gateway'),
    async () => ({})]) {
    store.clear(); blocked = false;
    saveUserKey('ABC123', 'key-zoe');
    assert.equal(await restoreGuest('ABC123', call), 'offline');
    assert.equal(loadUserKey('ABC123'), 'key-zoe');
  }
});

test('blocked storage works as before: nothing throws and the guest joins as new', async () => {
  store.clear(); blocked = true;
  saveUserKey('ABC123', 'key-zoe');
  forgetUserKey('ABC123');
  assert.equal(loadUserKey('ABC123'), '');
  assert.equal(await restoreGuest('ABC123', async () => assert.fail('nothing to check')), 'none');
  blocked = false;
});

test('api() errors carry the HTTP status and keep the body as the message', async () => {
  const realFetch = globalThis.fetch;
  globalThis.fetch = (async () => ({ ok: false, status: 401, text: async () => '{"detail":"Join the party first"}' })) as any;
  try {
    await assert.rejects(api('/party/ABC123/me'), (e: any) => e.status === 401 && e.message === '{"detail":"Join the party first"}');
  } finally { globalThis.fetch = realFetch; }
});

test('the guest page restores the seat on load, stores the key after a join, and never joins twice', () => {
  assert.match(guest, /useEffect\(\(\) => \{ restoreGuest\(code, api\)\.then\(r => \{ if \(typeof r === 'object'\) adopt\(r\); \}\)/);
  const i = guest.indexOf('async function joinParty(');
  const fn = guest.slice(i, guest.indexOf('\n  }\n', i));
  const restore = fn.indexOf('restoreGuest(code, api)');
  const post = fn.indexOf('/join`');
  assert.ok(restore >= 0 && post > restore, 'a stored seat is checked before any join is sent');
  assert.match(fn, /else if \(back === 'offline'\)/);
  assert.match(fn, /saveUserKey\(code, d\.user_key/);
  // the join form waits for the check, so a returning guest never sees it and taps Join again
  assert.match(guest, /if \(!userId && restoring\)/);
});
