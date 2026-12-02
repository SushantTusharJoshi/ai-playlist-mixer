// How the guest and host pages follow the room (owner decision 2026-12-02: 10 people, 1.5 s polls).

// Both pages pull the room this often. backend/load/sim.py models the same interval (Rates.poll_interval).
export const POLL_INTERVAL_MS = 1500;

// Guests per party, the same as MAX_GUESTS in backend/app/main.py. The host's device is not a member,
// so a full party is 9 guests plus the host: 10 people.
export const MAX_GUESTS = 9;
