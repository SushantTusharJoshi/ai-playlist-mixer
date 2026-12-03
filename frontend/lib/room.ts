// How the guest and host pages follow the room (owner decision 2026-12-02: 10 people, 1.5 s polls).

// Both pages pull the room this often. backend/load/sim.py models the same interval (Rates.poll_interval).
export const POLL_INTERVAL_MS = 1500;

// Guests per party, the same as MAX_GUESTS in backend/app/main.py. The host's device is not a member,
// so a full party is 9 guests plus the host: 10 people.
export const MAX_GUESTS = 9;

// Guests who left, oldest first, from the party history (`audit_log` in GET /party/{code}).
export type LeftGuest = { id: string; name: string; at: number };
export function leftGuests(auditLog: unknown): LeftGuest[] {
  if (!Array.isArray(auditLog)) return [];
  return auditLog.filter((e: any) => e && e.action === 'leave' && typeof e.name === 'string')
    .map((e: any) => ({ id: String(e.by ?? ''), name: e.name, at: Number(e.at) || 0 }));
}
