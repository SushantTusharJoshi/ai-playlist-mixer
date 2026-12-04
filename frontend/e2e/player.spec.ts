// The player widget in a real browser: the host's Next and Previous move the room one track each,
// and a guest on another browser follows. YouTube is faked at the network layer (see fixtures.ts).
import { test, expect, createParty, joinInBrowser, nowPlaying } from './fixtures';
import { POLL_INTERVAL_MS } from '../lib/room';

const TRACKS = [1, 2, 3].map(n => ({
  id: `e2e-track-${n}`, name: `Smoke Song ${n}`, artist: 'Test Band', genres: ['pop'],
  energy: 0.5, danceability: 0.5, popularity: 0.5, uri: null, album_art: null,
  youtube_id: `e2eVideo00${n}`,  // 11 characters, so the server treats it as a playable YouTube video
}));

test('Next and Previous move the room once, and a guest follows', async ({ page, api, newContext }) => {
  // The host page holds the host key in localStorage, as it does after Create a Party on this device.
  const { code, hostKey } = await createParty(api);
  for (const t of TRACKS) {
    const r = await api.post(`/party/${code}/add-track`, { data: t, headers: { 'X-Host-Key': hostKey } });
    expect((await r.json()).added).toBe(true);
  }
  await page.addInitScript(([c, k]) => localStorage.setItem(`host-key:${c}`, k), [code, hostKey]);
  await page.goto(`/host/${code}`);

  const guest = await (await newContext()).newPage();
  await joinInBrowser(guest, code, 'Casey');

  const hostPlayer = page.getByRole('region', { name: 'Now playing' });
  const guestPlayer = guest.getByRole('region', { name: 'Now playing' });
  const loads = () => page.evaluate(() => (window as unknown as { __ytLoads?: string[] }).__ytLoads || []);

  // Play starts the queue at the first track.
  await hostPlayer.getByRole('button', { name: 'Play' }).click();
  await expect(hostPlayer.locator('.player-title')).toHaveText('Smoke Song 1');
  await expect.poll(() => nowPlaying(api, code)).toMatchObject({ seq: 1, track_id: 'e2e-track-1' });
  await expect(guestPlayer.locator('.player-title')).toHaveText('Smoke Song 1');

  // Next moves exactly one track: song 2, seq 2 (not song 3, not seq 3).
  await hostPlayer.getByRole('button', { name: 'Next' }).click();
  await expect(hostPlayer.locator('.player-title')).toHaveText('Smoke Song 2');
  await expect.poll(() => nowPlaying(api, code)).toMatchObject({ seq: 2, track_id: 'e2e-track-2' });
  await expect(guestPlayer.locator('.player-title')).toHaveText('Smoke Song 2');

  // Previous moves exactly one track back.
  await hostPlayer.getByRole('button', { name: 'Previous' }).click();
  await expect(hostPlayer.locator('.player-title')).toHaveText('Smoke Song 1');
  await expect.poll(() => nowPlaying(api, code)).toMatchObject({ seq: 3, track_id: 'e2e-track-1' });
  await expect(guestPlayer.locator('.player-title')).toHaveText('Smoke Song 1');

  // Two poll intervals and more later nothing has moved on its own, and the host loaded each track's video once.
  await page.waitForTimeout(POLL_INTERVAL_MS * 2 + 500);
  expect(await nowPlaying(api, code)).toMatchObject({ seq: 3, track_id: 'e2e-track-1' });
  expect(await loads()).toEqual(['e2eVideo001', 'e2eVideo002', 'e2eVideo001']);
  await expect(guestPlayer.locator('.player-title')).toHaveText('Smoke Song 1');
});
