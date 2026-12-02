// Campaign tags (utm_source, utm_medium, utm_campaign) from the link a guest opened. They are kept in
// this tab's sessionStorage from the landing page to the join page and sent with the join, nothing
// else: no name, no device id. The server applies the same rules and only keeps counts.

export type Utm = { source?: string; medium?: string; campaign?: string };

const FIELDS = { utm_source: 'source', utm_medium: 'medium', utm_campaign: 'campaign' } as const;
const SAFE = /^[a-z0-9._-]{1,64}$/;
const STORE_KEY = 'utm';

// A tag value is kept only as a short, safe token: letters, digits, dot, underscore, hyphen, at most 64.
export function cleanUtmValue(v: string | null | undefined): string | undefined {
  const s = (v ?? '').trim().toLowerCase();
  return SAFE.test(s) ? s : undefined;
}

// The tags in a query string such as "?utm_source=flyer&utm_medium=qr". Unknown keys are ignored.
export function utmFromSearch(search: string): Utm {
  const params = new URLSearchParams(search);
  const out: Utm = {};
  for (const [param, field] of Object.entries(FIELDS)) {
    const v = cleanUtmValue(params.get(param));
    if (v) out[field] = v;
  }
  return out;
}

export function hasUtm(u: Utm): boolean {
  return !!(u.source || u.medium || u.campaign);
}

// Landing and join pages: keep the tags of the link this tab arrived on (a new tagged link replaces them).
export function rememberUtm(search: string): void {
  const u = utmFromSearch(search);
  if (!hasUtm(u)) return;
  try { sessionStorage.setItem(STORE_KEY, JSON.stringify(u)); } catch {}
}

// The tags to send with the join, cleaned again in case storage was edited.
export function loadUtm(): Utm | null {
  try {
    const raw = JSON.parse(sessionStorage.getItem(STORE_KEY) || 'null');
    if (!raw || typeof raw !== 'object') return null;
    const u: Utm = {};
    for (const field of Object.values(FIELDS)) {
      const v = cleanUtmValue(typeof raw[field] === 'string' ? raw[field] : undefined);
      if (v) u[field] = v;
    }
    return hasUtm(u) ? u : null;
  } catch { return null; }
}
