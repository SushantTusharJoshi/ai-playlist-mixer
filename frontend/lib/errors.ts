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
