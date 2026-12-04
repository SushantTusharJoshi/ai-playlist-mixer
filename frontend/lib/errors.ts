// What a person sees when an API call fails. api() throws an Error whose message is the response body;
// FastAPI puts the reason in "detail" (for example the 503 "Too many live parties, try again later").
// A failed fetch (offline, server down) has no body, so it gets the fallback.
export function errorMessage(err: unknown, fallback: string): string {
  const text = err instanceof Error ? err.message : '';
  try {
    const detail = JSON.parse(text)?.detail;
    if (typeof detail === 'string' && detail.trim()) return detail;
  } catch {}
  return fallback;
}

// What the host sees when a veto is refused. 409 (playing track, veto limit) keeps the server's
// own words; 404 and 403 get a plainer sentence.
export function vetoErrorMessage(err: unknown): string {
  const detail = errorMessage(err, '');
  if (detail === 'Track is not in the queue') return 'That track already left the queue';
  if (detail === 'Host key required') return 'Only the device that created this party can veto';
  return detail || 'Could not veto this track. Try again.';
}

// What a guest sees when a vote is refused: the server's own sentence ("You already voted on this
// track"), plainer words for a track that left the queue or a seat the server no longer knows.
export function voteErrorMessage(err: unknown): string {
  const detail = errorMessage(err, '');
  if (detail === 'Track is not in the queue') return 'That track already left the queue';
  if (detail === 'Join the party first') return 'Your seat was not found. Reload the page to join again.';
  return detail || 'Could not vote. Check your connection and try again.';
}

// What a guest sees when a join is refused: the server's own short sentences ("Party is full (9 guests plus the host, 10 people)",
// "Enter a name"), plainer words for the rest, and never the raw reply.
export function joinErrorMessage(err: unknown): string {
  const detail = errorMessage(err, '');
  if (detail.startsWith('Pick from:')) return 'Pick a genre from the list, or leave it blank.';
  if (detail === 'Party not found') return 'This party has ended or the code is wrong. Check the link with the host.';
  return detail || 'Could not join. Check your connection and try again.';
}

// What a guest sees when an end-of-night rating is refused: the server's own sentence ("You already gave
// that rating", the 429 for too many changes), plainer words for a seat the server no longer knows.
export function rateErrorMessage(err: unknown): string {
  const detail = errorMessage(err, '');
  if (detail === 'Join the party first') return 'Your seat was not found. Reload the page to join again.';
  return detail || 'Could not save your rating. Check your connection and try again.';
}
