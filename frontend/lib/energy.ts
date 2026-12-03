// Energy transitions between neighbouring queue tracks (energy is 0 to 1 on every queue item).
// The order is set by the server's rerank (backend/app/agents/fairness_agent.py), which avoids a step
// larger than MAX_ENERGY_JUMP when one of the next few tracks that fit the genre rule is gentler.

export const MAX_ENERGY_JUMP = 0.3;  // the same as MAX_ENERGY_JUMP in fairness_agent.py
const STEADY = 0.1;  // a smaller step reads as steady

export type Transition = { energy: number; kind: 'start' | 'steady' | 'up' | 'down'; big: boolean };

// Per track id, in play order (the queue as the server sent it, not a re-sorted view).
export function energyTransitions(queue: { track_id: string; energy?: number }[]): Record<string, Transition> {
  const out: Record<string, Transition> = {};
  let prev: number | null = null;
  for (const q of queue) {
    const e = typeof q.energy === 'number' && Number.isFinite(q.energy) ? Math.min(1, Math.max(0, q.energy)) : 0.5;
    const step = prev === null ? 0 : e - prev;
    const kind = prev === null ? 'start' : Math.abs(step) <= STEADY ? 'steady' : step > 0 ? 'up' : 'down';
    out[q.track_id] = { energy: Math.round(e * 100), kind, big: prev !== null && Math.abs(step) > MAX_ENERGY_JUMP };
    prev = e;
  }
  return out;
}

const ARROW = { start: '', steady: '→', up: '↑', down: '↓' } as const;
const WORDS = { start: 'first track', steady: 'steady from the track before', up: 'up from the track before', down: 'down from the track before' } as const;

// Short tag text, for example "energy 72 ↑".
export function energyText(t: Transition): string {
  return `energy ${t.energy}${ARROW[t.kind] ? ` ${ARROW[t.kind]}` : ''}`;
}
// The same in words, for screen readers and the tooltip, for example "Energy 72 of 100, up from the track before, a big jump".
export function energyLabel(t: Transition): string {
  return `Energy ${t.energy} of 100, ${WORDS[t.kind]}${t.big ? ', a big jump' : ''}`;
}
