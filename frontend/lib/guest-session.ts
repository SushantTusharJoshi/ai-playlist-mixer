// A guest's seat in a party is the user key that /join returned. It is kept per party in this
// browser's localStorage, so a reload, a locked phone or a later visit gets the same seat back
// instead of joining again as a second member (or, in a full party, being refused).
// The key is the only proof of a seat: the page checks it with GET /party/{code}/me and never
// looks a guest up by name. If storage is blocked (private mode, site data off) nothing breaks:
// the key then lives only in the open page, as it did before, and a reload asks to join again.

export type Guest = { userId: string; userKey: string; name: string };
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
    return { userId: d.user_id, userKey, name: typeof d.display_name === 'string' ? d.display_name : '' };
  } catch (e: any) {
    if (e?.status === 401 || e?.status === 404) { forgetUserKey(code); return 'none'; }
    return 'offline';
  }
}
