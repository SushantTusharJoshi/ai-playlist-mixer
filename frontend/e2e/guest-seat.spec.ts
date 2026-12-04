// Guest seat in a real browser: reload keeps the seat, the seat retry button after a failed check, and Leave.
import { test, expect, createParty, joinGuests, joinInBrowser, members, storedSeatKey } from './fixtures';
import { BASE_URL } from './env';

test('a guest who reloads keeps their seat', async ({ page, api }) => {
  const { code } = await createParty(api);
  await joinInBrowser(page, code, 'Sam');
  const key = await storedSeatKey(page, code);
  expect(key).toBeTruthy();
  const before = await members(api, code);
  expect(before.map(m => m.display_name)).toEqual(['Sam']);

  await page.reload();

  // Straight back into the party view, not the join form, as the same member.
  await expect(page.getByRole('heading', { name: 'Party', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Join Party' })).toHaveCount(0);
  await expect(page.locator('.user-chip.active', { hasText: 'Sam' })).toBeVisible();
  expect(await storedSeatKey(page, code)).toBe(key);
  const me = await api.get(`/party/${code}/me`, { headers: { 'X-User-Key': key! } });
  expect((await me.json()).user_id).toBe(before[0].id);
  expect(await members(api, code)).toEqual(before);  // no second member was added
});

test('in a full party a new join is refused, and a seated guest gets back in with the seat retry button', async ({ page, api, newContext }) => {
  const { code } = await createParty(api);
  await joinGuests(api, code, 8);
  await joinInBrowser(page, code, 'Riley');
  expect(await members(api, code)).toHaveLength(9);

  // A tenth person, on another phone, is refused: the button says the party is full, and so does the server.
  const other = await (await newContext()).newPage();
  await other.goto(`/party/${code}`);
  await expect(other.getByRole('button', { name: 'Party is full' })).toBeDisabled();
  const refused = await api.post(`/party/${code}/join`, { data: { display_name: 'Tenth', genre: '' } });
  expect(refused.status()).toBe(400);
  expect(await refused.text()).toContain('Party is full');

  // Riley's seat check gets a 502 (as during a deploy) when the page reloads. The CORS header lets the page
  // read the 502 itself, so this goes through the 5xx path and not a network error.
  await page.route(`**/party/${code}/me`, route => route.fulfill({
    status: 502, body: 'Bad Gateway', headers: { 'Access-Control-Allow-Origin': BASE_URL },
  }));
  await page.reload();
  await expect(page.getByText('Could not reach the party. Retrying...')).toBeVisible();
  await expect(page.getByText('Still could not reach the party. Your seat is saved, so try again in a moment.')).toBeVisible({ timeout: 20_000 });
  const retry = page.getByRole('button', { name: 'Try my seat again' });
  await expect(retry).toBeVisible();
  // The stored seat still counts: Riley is not told the party is full, and the key is kept.
  await expect(page.getByRole('button', { name: 'Join the Party' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Party is full' })).toHaveCount(0);
  expect(await storedSeatKey(page, code)).toBeTruthy();

  // The server answers again: the retry button brings back the same seat, without joining a second time.
  await page.unroute(`**/party/${code}/me`);
  await retry.click();
  await expect(page.getByRole('heading', { name: 'Party', exact: true })).toBeVisible();
  await expect(page.locator('.user-chip.active', { hasText: 'Riley' })).toBeVisible();
  const after = await members(api, code);
  expect(after).toHaveLength(9);
  expect(after.filter(m => m.display_name === 'Riley')).toHaveLength(1);
});

test('Leave asks first, says "You left the party" and frees the seat', async ({ page, api }) => {
  const { code } = await createParty(api);
  await joinGuests(api, code, 8);
  await joinInBrowser(page, code, 'Jordan');
  const key = await storedSeatKey(page, code);
  expect(await members(api, code)).toHaveLength(9);

  await page.getByRole('button', { name: 'Leave' }).click();
  const confirm = page.getByRole('alertdialog');
  await expect(confirm).toContainText('Leave the party? Your seat goes to someone else.');
  expect(await members(api, code)).toHaveLength(9);  // nothing happens before the guest says yes
  await confirm.getByRole('button', { name: 'Yes, leave' }).click();

  await expect(page.getByRole('alert').filter({ hasText: 'You left the party' })).toHaveText('You left the party. Your votes and added songs stay.');
  await expect(page.getByRole('heading', { name: 'Join Party' })).toBeVisible();
  expect(await storedSeatKey(page, code)).toBeNull();

  // The seat is free: Jordan is gone, the old key no longer works, and a new guest can take the place.
  const left = await members(api, code);
  expect(left).toHaveLength(8);
  expect(left.map(m => m.display_name)).not.toContain('Jordan');
  expect((await api.get(`/party/${code}/me`, { headers: { 'X-User-Key': key! } })).status()).toBe(401);
  const newcomer = await api.post(`/party/${code}/join`, { data: { display_name: 'Newcomer', genre: '' } });
  expect(newcomer.status()).toBe(200);
});
