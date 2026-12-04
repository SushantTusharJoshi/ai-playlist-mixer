// Shared setup for the browser smoke tests.
// - Every browser context answers requests to localhost and 127.0.0.1 only. The YouTube IFrame API script
//   is replaced by the small fake below; any other outside request is blocked and fails the test.
// - `api` calls the local backend directly, to set up parties and to check what the server holds.
import { test as base, expect } from '@playwright/test';
import type { APIRequestContext, BrowserContext, Page } from '@playwright/test';
import { API_BASE, BASE_URL, isLocalHost } from './env';

export { expect };

const YOUTUBE_IFRAME_API = 'https://www.youtube.com/iframe_api';

// Stands in for https://www.youtube.com/iframe_api: a YT.Player that plays nothing, reports "playing"
// after each load and records the video ids it was asked to load in window.__ytLoads.
const FAKE_YOUTUBE_API = `
window.__ytLoads = [];
window.YT = { Player: function (el, opts) {
  var self = this, state = -1;
  function emit(s) { state = s; setTimeout(function () { opts.events.onStateChange({ data: s, target: self }); }, 0); }
  self.loadVideoById = function (a) { window.__ytLoads.push(a.videoId); emit(1); };
  self.cueVideoById = function (a) { window.__ytLoads.push(a.videoId); emit(5); };
  self.playVideo = function () { emit(1); };
  self.pauseVideo = function () { emit(2); };
  self.seekTo = function () {};
  self.getCurrentTime = function () { return 0; };
  self.getDuration = function () { return 180; };
  self.getPlayerState = function () { return state; };
  self.destroy = function () {};
  setTimeout(function () { opts.events.onReady({ target: self }); }, 0);
} };
if (window.onYouTubeIframeAPIReady) window.onYouTubeIframeAPIReady();
`;

async function keepLocal(context: BrowserContext, blocked: string[]) {
  await context.route('**/*', route => {
    const url = route.request().url();
    if (url === YOUTUBE_IFRAME_API) return route.fulfill({ contentType: 'text/javascript', body: FAKE_YOUTUBE_API });
    if (isLocalHost(new URL(url).hostname)) return route.continue();
    blocked.push(url);
    return route.abort('blockedbyclient');
  });
}

type Fixtures = {
  api: APIRequestContext;
  // A second, separate browser (another phone in the room), with the same local-only rule.
  newContext: () => Promise<BrowserContext>;
};

export const test = base.extend<Fixtures>({
  context: async ({ context }, provide) => {
    const blocked: string[] = [];
    await keepLocal(context, blocked);
    await provide(context);
    expect(blocked, 'requests to hosts other than localhost').toEqual([]);
  },
  newContext: async ({ browser }, provide) => {
    const made: { context: BrowserContext; blocked: string[] }[] = [];
    await provide(async () => {
      const context = await browser.newContext({ baseURL: BASE_URL });
      const blocked: string[] = [];
      await keepLocal(context, blocked);
      made.push({ context, blocked });
      return context;
    });
    for (const m of made) {
      await m.context.close();
      expect(m.blocked, 'requests to hosts other than localhost').toEqual([]);
    }
  },
  api: async ({ playwright }, provide) => {
    const ctx = await playwright.request.newContext({ baseURL: API_BASE });
    await provide(ctx);
    await ctx.dispose();
  },
});

// ── Helpers ──

// A party made through the API: its code and host key.
export async function createParty(api: APIRequestContext): Promise<{ code: string; hostKey: string }> {
  const r = await api.post('/party/create', { data: { host_id: 'host', theme: 'e2e' } });
  expect(r.status()).toBe(200);
  const d = await r.json();
  return { code: d.code, hostKey: d.host_key };
}

// Guests who join through the API (the other phones in the room).
export async function joinGuests(api: APIRequestContext, code: string, count: number): Promise<void> {
  for (let i = 1; i <= count; i++) {
    const r = await api.post(`/party/${code}/join`, { data: { display_name: `Guest ${i}`, genre: '' } });
    expect(r.status()).toBe(200);
  }
}

export async function members(api: APIRequestContext, code: string): Promise<{ id: string; display_name: string }[]> {
  const r = await api.get(`/party/${code}/poll`);
  expect(r.status()).toBe(200);
  return (await r.json()).members;
}

export async function nowPlaying(api: APIRequestContext, code: string): Promise<{ seq: number; track_id: string }> {
  const r = await api.get(`/party/${code}/poll`);
  expect(r.status()).toBe(200);
  return (await r.json()).now_playing;
}

// The guest page: fill in a name and join, then wait for the party view.
export async function joinInBrowser(page: Page, code: string, name: string): Promise<void> {
  await page.goto(`/party/${code}`);
  await expect(page.getByRole('heading', { name: 'Join Party' })).toBeVisible();
  await page.getByPlaceholder('Your name').fill(name);
  await page.getByRole('button', { name: 'Join the Party' }).click();
  await expect(page.getByRole('heading', { name: 'Party', exact: true })).toBeVisible();
}

export async function storedSeatKey(page: Page, code: string): Promise<string | null> {
  return page.evaluate(c => localStorage.getItem(`user-key:${c}`), code);
}
