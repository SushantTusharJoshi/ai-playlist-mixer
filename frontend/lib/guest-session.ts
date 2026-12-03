// A guest's seat in a party is the user key that /join returned. It is kept per party in this
// browser's localStorage, so a reload, a locked phone or a later visit gets the same seat back
// instead of joining again as a second member (or, in a full party, being refused).
// The key is the only proof of a seat: the page checks it with GET /party/{code}/me and never
// looks a guest up by name. If storage is blocked (private mode, site data off) nothing breaks:
// the key then lives only in the open page, as it did before, and a reload asks to join again.

// `votes` is this guest's own current choice per track (1 or -1), as the server has it, so a restored
// page shows the arrows the guest already pressed.
export type Guest = { userId: string; userKey: string; name: string; votes: Record<string, number> };
type Call = (path: string, opts?: RequestInit) => Promise<any>;

function keyName(code: string) { return `user-key:${code}`; }
export function saveUserKey(code: string, key: string) {
  try { localStorage.setItem(keyName(code), key); } catch {}
}
export function loadUserKey(code: string): string {
  try { return localStorage.getItem(keyName(code)) || ''; } catch { return ''; }
}
export function forgetUserKey(code: string) {
  try { localStorage.removeItem(keyName(code)); } catch {}
}

// Only well-formed choices are kept: a track id and 1 or -1.
function ownVotes(raw: unknown): Record<string, number> {
  const out: Record<string, number> = {};
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
    for (const [track, v] of Object.entries(raw as Record<string, unknown>)) if (v === 1 || v === -1) out[track] = v;
  }
  return out;
}

// The stored seat for this party, checked with the server.
//   a Guest    the server knows the key: same member, same seat, nothing new is added
//   'none'     no key stored, or the server answered 401 (unknown key) or 404 (party gone): the key is dropped
//   'offline'  no answer (network down, 5xx during a deploy): the key is kept for the next try
export async function restoreGuest(code: string, call: Call): Promise<Guest | 'none' | 'offline'> {
  const userKey = loadUserKey(code);
  if (!userKey) return 'none';
  try {
    const d = await call(`/party/${code}/me`, { headers: { 'X-User-Key': userKey } });
    if (typeof d?.user_id !== 'string' || !d.user_id) return 'offline';
    return { userId: d.user_id, userKey, name: typeof d.display_name === 'string' ? d.display_name : '', votes: ownVotes(d.votes) };
  } catch (e: any) {
    if (e?.status === 401 || e?.status === 404) { forgetUserKey(code); return 'none'; }
    return 'offline';
  }
}

// Whether this browser holds a seat key for the party. The page asks this on mount, so a first-time
// visitor goes straight to the join form and only a returning guest sees "Rejoining the party...".
export function hasStoredSeat(code: string): boolean {
  return loadUserKey(code) !== '';
}

export const RETRYING_MESSAGE = 'Could not reach the party. Retrying...';
// Shown on the join form once the retries stop, with a button that checks the same stored seat again
// (Join also checks it before joining). The key stays stored.
export const GAVE_UP_MESSAGE = 'Still could not reach the party. Your seat is saved, so try again in a moment.';
// Tries of the stored seat on page load before the join form shows (about 6 s at the 1.5 s poll interval).
export const RESTORE_MAX_TRIES = 5;

// The stored seat, tried again while the server cannot be reached (for example a 502 just after a
// deploy), so a returning guest is never left at the join form of a party that looks full.
//   a Guest    the seat came back
//   'none'     no key, or the server dropped it (401, 404)
//   'offline'  still no answer after `maxTries` tries (default RESTORE_MAX_TRIES): the key is kept
//   'stopped'  the page closed first
// `onOffline` runs after each try with no answer, then `wait` decides when to try again.
export async function restoreWithRetry(code: string, call: Call, opts: {
  onOffline: () => void; wait: () => Promise<void>; stopped: () => boolean; maxTries?: number;
}): Promise<Guest | 'none' | 'offline' | 'stopped'> {
  const maxTries = opts.maxTries ?? RESTORE_MAX_TRIES;
  for (let tries = 1; ; tries++) {
    if (opts.stopped()) return 'stopped';
    const r = await restoreGuest(code, call);
    if (r !== 'offline') return r;
    opts.onOffline();
    if (tries >= maxTries) return 'offline';
    await opts.wait();
  }
}

// Leave the party: the server frees the seat and stops the key working; the stored key goes too.
// The guest's votes and added songs stay in the party, credited to them.
//   'left'     done, or the server already did not know the key or the party (401, 404)
//   'offline'  no answer: still a member, the key is kept so the guest can try again
export async function leaveParty(code: string, userKey: string, call: Call): Promise<'left' | 'offline'> {
  try {
    await call(`/party/${code}/leave`, { method: 'POST', headers: { 'X-User-Key': userKey } });
  } catch (e: any) {
    if (e?.status !== 401 && e?.status !== 404) return 'offline';
  }
  forgetUserKey(code);
  return 'left';
}
