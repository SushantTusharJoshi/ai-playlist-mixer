// End-of-night rating (proposal: "80% satisfaction"). Each guest taps 1 to 5 once and can change it.
// A 4 or a 5 counts as satisfied; the server counts (backend/app/main.py, SATISFIED_FROM) and only the
// host can read the totals (GET /party/{code}/ratings). Nobody sees who gave which rating.
export const RATING_VALUES = [1, 2, 3, 4, 5] as const;
export const SATISFIED_FROM = 4;
export const RATING_WORDS: Record<number, string> = { 1: 'not for me', 2: 'meh', 3: 'okay', 4: 'good', 5: 'loved it' };
// The host page reads the totals this often; ratings come in at the end of the night, not every poll.
export const RATINGS_INTERVAL_MS = 10000;

export type RatingCounts = { rated: number; satisfied: number; share_satisfied: number | null; guests: number };

// The host's line, for example "5 ratings, 3 satisfied (60%)".
export function ratingSummary(c: unknown): string {
  const r = c as Partial<RatingCounts> | null;
  const rated = Number(r?.rated);
  const satisfied = Number(r?.satisfied);
  if (!Number.isInteger(rated) || rated <= 0 || !Number.isInteger(satisfied) || satisfied < 0 || satisfied > rated) {
    return 'No ratings yet';
  }
  const share = Math.round((satisfied / rated) * 100);
  return `${rated} ${rated === 1 ? 'rating' : 'ratings'}, ${satisfied} satisfied (${share}%)`;
}
