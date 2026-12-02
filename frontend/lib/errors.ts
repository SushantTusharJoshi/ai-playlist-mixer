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
