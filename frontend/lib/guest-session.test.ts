// A guest who reloads or comes back keeps their seat (acceptance pass 2026-12-02, Fix 1).
// Run with `npm test` (node --test, Node 23.6+ strips the types; no extra packages).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { GAVE_UP_MESSAGE, RESTORE_MAX_TRIES, RETRYING_MESSAGE, forgetUserKey, hasStoredSeat, loadUserKey, restoreGuest, restoreWithRetry, saveUserKey } from './guest-session.ts';
import { api } from './api.ts';
import { voteErrorMessage } from './errors.ts';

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
  assert.deepEqual(await restoreGuest('ABC123', me), { userId: 'user-1', userKey: 'key-zoe', name: 'Zoe Hart', votes: {} });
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
  // on load: only with a stored key, retried while offline, and the seat it finds is adopted
  assert.match(guest, /if \(!hasStoredSeat\(code\)\) \{ setRestoring\('done'\); return; \}\n    setRestoring\('checking'\);\n    restoreWithRetry\(code, api, \{/);
  assert.match(guest, /\}\)\.then\(r => \{\n      if \(stopped\) return;\n      if \(typeof r === 'object'\) adopt\(r\);/);
  const i = guest.indexOf('async function joinParty(');
  const fn = guest.slice(i, guest.indexOf('\n  }\n', i));
  const restore = fn.indexOf('restoreGuest(code, api)');
  const post = fn.indexOf('/join`');
  assert.ok(restore >= 0 && post > restore, 'a stored seat is checked before any join is sent');
  assert.match(fn, /else if \(back === 'offline'\)/);
  assert.match(fn, /saveUserKey\(code, d\.user_key/);
  // the join form waits for the check, so a returning guest never sees it and taps Join again
  assert.match(guest, /if \(!userId && restoring !== 'done'\)/);
});

// Review of PR #40, fix 1: a 502 on mount left a returning guest at the join form of a full party.
test('with no answer the stored seat is tried again until it comes back, and the key is kept', async () => {
  store.clear(); blocked = false;
  saveUserKey('ABC123', 'key-zoe');
  let tries = 0, offline = 0, waits = 0;
  const flaky = async () => {
    tries += 1;
    if (tries <= 2) throw Object.assign(new Error('Bad Gateway'), { status: 502 });
    return { user_id: 'user-1', display_name: 'Zoe Hart', genre: 'jazz' };
  };
  const r = await restoreWithRetry('ABC123', flaky, {
    onOffline: () => { offline += 1; }, wait: async () => { waits += 1; }, stopped: () => false });
  assert.deepEqual(r, { userId: 'user-1', userKey: 'key-zoe', name: 'Zoe Hart', votes: {} });
  assert.deepEqual([tries, offline, waits], [3, 2, 2]);
  assert.equal(loadUserKey('ABC123'), 'key-zoe');
});

test('a retry that gets 401 drops the key and ends the retries; a closed page stops them', async () => {
  store.clear(); blocked = false;
  saveUserKey('ABC123', 'old-key');
  let tries = 0;
  const call = async () => {
    tries += 1;
    if (tries === 1) throw new TypeError('Failed to fetch');
    throw Object.assign(new Error('{"detail":"Join the party first"}'), { status: 401 });
  };
  const opts = { onOffline: () => {}, wait: async () => {}, stopped: () => false };
  assert.equal(await restoreWithRetry('ABC123', call, opts), 'none');
  assert.equal(tries, 2);
  assert.equal(loadUserKey('ABC123'), '');

  saveUserKey('ABC123', 'key-zoe');
  let closed = false, calls = 0;
  const down = async () => { calls += 1; throw new TypeError('Failed to fetch'); };
  assert.equal(await restoreWithRetry('ABC123', down, {
    onOffline: () => {}, wait: async () => { closed = true; }, stopped: () => closed }), 'stopped');
  assert.equal(calls, 1);
});

test('the guest page says it is retrying on mount and keeps Join open while a seat key is stored', () => {
  assert.equal(RETRYING_MESSAGE, 'Could not reach the party. Retrying...');
  assert.match(guest, /onOffline: \(\) => setRestoreMsg\(RETRYING_MESSAGE\)/);
  assert.match(guest, /wait: \(\) => new Promise\(r => setTimeout\(r, POLL_INTERVAL_MS\)\)/);
  assert.match(guest, /\{restoreMsg \|\| 'Rejoining the party\.\.\.'\}/);
  assert.match(guest, /const full = members\.length >= MAX_GUESTS && !loadUserKey\(code\);/);
});

// Review of PR #40, nit 5: a first-time visitor saw "Rejoining the party..." until the check ended.
test('only a stored key starts the rejoin check; a first-time visitor goes straight to the join form', () => {
  store.clear(); blocked = false;
  assert.equal(hasStoredSeat('ABC123'), false);
  saveUserKey('ABC123', 'key-zoe');
  assert.equal(hasStoredSeat('ABC123'), true);
  blocked = true;
  assert.equal(hasStoredSeat('ABC123'), false);
  blocked = false;
  // 'unknown' renders nothing, and 'Rejoining' shows only while 'checking'
  assert.match(guest, /useState<'unknown' \| 'checking' \| 'done'>\('unknown'\)/);
  assert.match(guest, /\{restoring === 'checking' &&/);
});

// Review of PR #40, nit 6: a restored page showed none of the guest's earlier votes, and a repeat tap
// failed silently.
test('a restored seat brings back the guest\'s own vote choices, and only well-formed ones', async () => {
  store.clear(); blocked = false;
  saveUserKey('ABC123', 'key-zoe');
  const me = async () => ({ user_id: 'user-1', display_name: 'Zoe Hart', genre: 'jazz',
    votes: { p01: 1, r02: -1, bad: 2, worse: '1', zero: 0 } });
  const r = await restoreGuest('ABC123', me);
  assert.ok(typeof r === 'object');
  assert.deepEqual(r.votes, { p01: 1, r02: -1 });
  for (const votes of [undefined, null, [1, -1], 'x']) {
    const g = await restoreGuest('ABC123', async () => ({ user_id: 'user-1', display_name: 'Zoe', votes }));
    assert.ok(typeof g === 'object');
    assert.deepEqual(g.votes, {});
  }
});

test('the guest page shows restored votes and a refused vote instead of hiding it', () => {
  assert.match(guest, /function adopt\(g: Guest\) \{[^}]*setVoted\(g\.votes\);/);
  const i = guest.indexOf('async function vote(');
  const fn = guest.slice(i, guest.indexOf('\n  }\n', i));
  assert.match(fn, /catch \(e\) \{ setVoteMsg\(voteErrorMessage\(e\)\); \}/);
  assert.doesNotMatch(fn, /catch \{\}/);
  assert.match(guest, /\{voteMsg && <p role="alert"/);
});

test('a refused vote reads as a plain sentence, never the raw reply', () => {
  const fail = (detail: string) => new Error(JSON.stringify({ detail }));
  assert.equal(voteErrorMessage(fail('You already voted on this track')), 'You already voted on this track');
  assert.equal(voteErrorMessage(fail('Track is not in the queue')), 'That track already left the queue');
  assert.equal(voteErrorMessage(fail('Join the party first')), 'Your seat was not found. Reload the page to join again.');
  assert.equal(voteErrorMessage(new TypeError('Failed to fetch')), 'Could not vote. Check your connection and try again.');
});

// Night 2, item 2: an unexpected status (a 500 that never clears, a 403) made the page retry forever.
test('the seat check stops after a few tries with no answer, and keeps the key for Join', async () => {
  assert.ok(RESTORE_MAX_TRIES >= 2 && RESTORE_MAX_TRIES <= 10);
  for (const call of [failWith(500, 'Internal Server Error'), failWith(403, 'Forbidden'), async () => ({})]) {
    store.clear(); blocked = false;
    saveUserKey('ABC123', 'key-zoe');
    let tries = 0, offline = 0, waits = 0;
    const counted = async () => { tries += 1; return call(); };
    const r = await restoreWithRetry('ABC123', counted, {
      onOffline: () => { offline += 1; }, wait: async () => { waits += 1; }, stopped: () => false });
    assert.equal(r, 'offline');
    assert.deepEqual([tries, offline, waits], [RESTORE_MAX_TRIES, RESTORE_MAX_TRIES, RESTORE_MAX_TRIES - 1]);
    assert.equal(loadUserKey('ABC123'), 'key-zoe');
  }
  store.clear(); saveUserKey('ABC123', 'key-zoe');
  let n = 0;
  assert.equal(await restoreWithRetry('ABC123', async () => { n += 1; throw new TypeError('Failed to fetch'); },
    { onOffline: () => {}, wait: async () => {}, stopped: () => false, maxTries: 2 }), 'offline');
  assert.equal(n, 2);
});

test('after the retries stop the join form shows a plain message and a button that tries the stored seat again', () => {
  assert.doesNotMatch(GAVE_UP_MESSAGE, /[\u2013\u2014]/);
  assert.match(guest, /setRestoreMsg\(r === 'offline' \? GAVE_UP_MESSAGE : ''\); setRestoring\('done'\);/);
  const form = guest.slice(guest.indexOf('if (!userId) {'));
  assert.match(form, /\{restoreMsg && hasStoredSeat\(code\) && \(\n\s*<div role="status"/);
  assert.match(form, /<p [^>]*>\{restoreMsg\}<\/p>\n\s*<button className="btn btn-secondary" onClick=\{retrySeat\}/);
  const i = guest.indexOf('async function retrySeat(');
  const fn = guest.slice(i, guest.indexOf('\n  }\n', i));
  // the same key, checked by the key alone: never a join, never a name
  assert.match(fn, /const back = await restoreGuest\(code, api\);/);
  assert.match(fn, /if \(typeof back === 'object'\) \{ adopt\(back\);/);
  assert.doesNotMatch(fn, /\/join`|userName/);
  // Join still checks the stored seat before it sends a join
  const j = guest.indexOf('async function joinParty(');
  const join = guest.slice(j, guest.indexOf('\n  }\n', j));
  assert.ok(join.indexOf('restoreGuest(code, api)') >= 0 && join.indexOf('restoreGuest(code, api)') < join.indexOf('/join`'));
});
