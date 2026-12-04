// Browser smoke tests (frontend/e2e). They start a local backend with every provider key empty (local
// catalog, template summary, no Spotify, YouTube or LLM calls) and a production build of this site that
// talks to it. e2e/env.ts refuses any base URL that is not localhost or 127.0.0.1, and e2e/fixtures.ts
// blocks every browser request to another host. Run with `npm run e2e`.
import { defineConfig, devices } from '@playwright/test';
import { API_BASE, BASE_URL } from './e2e/env';

const api = new URL(API_BASE);
const site = new URL(BASE_URL);

export default defineConfig({
  testDir: './e2e',
  outputDir: './e2e/test-results',
  fullyParallel: true,
  workers: 2,
  retries: 0,  // a flaky test should fail, not pass on a second try
  forbidOnly: !!process.env.CI,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: [['list'], ['html', { outputFolder: './e2e/report', open: 'never' }]],
  use: {
    baseURL: BASE_URL,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: [
    {
      // The backend with no keys and no saved state, so nothing leaves this machine and every run starts empty.
      command: `${process.env.E2E_PYTHON || 'python3'} -m uvicorn app.main:app --host ${api.hostname} --port ${api.port}`,
      cwd: '../backend',
      url: `${API_BASE}/health`,
      reuseExistingServer: false,
      timeout: 60_000,
      env: {
        APP_ENV: 'local',
        FRONTEND_URL: BASE_URL,  // CORS allows the test site
        BACKEND_URL: API_BASE,
        SPOTIFY_CLIENT_ID: '', SPOTIFY_CLIENT_SECRET: '',
        YOUTUBE_API_KEY: '',
        GROQ_API_KEY: '', OPENAI_API_KEY: '', BEDROCK_MODEL_ID: '', LLM_PROVIDER: '',
        ROOM_STATE_PATH: '',  // persistence off
      },
    },
    {
      // A production build pointed at the local backend (NEXT_PUBLIC_API_BASE is inlined at build time).
      command: `npx next build && npx next start -H ${site.hostname} -p ${site.port}`,
      url: BASE_URL,
      reuseExistingServer: false,
      timeout: 300_000,
      env: { NEXT_PUBLIC_API_BASE: API_BASE },
    },
  ],
});
