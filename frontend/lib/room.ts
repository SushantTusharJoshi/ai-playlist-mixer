// How the guest and host pages follow the room (owner decision 2026-12-02: 10 people, 1.5 s polls).

// Both pages pull the room this often. backend/load/sim.py models the same interval (Rates.poll_interval).
export const POLL_INTERVAL_MS = 1500;

// Guests per party, the same as MAX_GUESTS in backend/app/main.py. The host's device is not a member,
// so a full party is 9 guests plus the host: 10 people.
export const MAX_GUESTS = 9;

// Guests who left, from the party's leave records (`left_log` in GET /party/{code}), for the host page:
// one line per guest, names that are in the party again left out, and only the latest LEFT_SHOWN.
export const LEFT_SHOWN = 20;
export type LeftGuest = { id: string; name: string; at: number };
export function leftGuests(leftLog: unknown, members: unknown = []): LeftGuest[] {
  if (!Array.isArray(leftLog)) return [];
  const here = new Set(Array.isArray(members) ? members.map((m: any) => m?.display_name).filter((n: unknown) => typeof n === 'string') : []);
  const latest = new Map<string, LeftGuest>();
  for (const e of leftLog as any[]) {
    if (!e || e.action !== 'leave' || typeof e.name !== 'string' || here.has(e.name)) continue;
    const g = { id: String(e.by ?? ''), name: e.name, at: Number(e.at) || 0 };
    latest.delete(g.id); latest.set(g.id, g);  // one line per guest, at their latest leave
  }
  return [...latest.values()].sort((a, b) => a.at - b.at).slice(-LEFT_SHOWN);
}
