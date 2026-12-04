// The host page's join QR code in a real browser.
import qrcode from 'qrcode-generator';
import { test, expect } from './fixtures';
import { BASE_URL } from './env';
import { joinUrl, qrSvg, svgDataUrl } from '../lib/join-qr';

test('the host page shows the join QR, and its link text is the join URL', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Create a Party' }).click();
  await page.waitForURL(/\/host\/[A-Z0-9]+$/);
  const code = page.url().split('/host/')[1];
  const url = joinUrl(BASE_URL, code);
  expect(url).toBe(`${BASE_URL}/party/${code}`);

  const qr = page.locator('#join-qr');
  const img = qr.getByRole('img', { name: `QR code that opens the join link for party ${code}` });
  await expect(img).toBeVisible();
  const link = qr.locator('a.qr-link');
  await expect(link).toHaveText(url);
  await expect(link).toHaveAttribute('href', url);

  // The picture encodes that same link: rebuild it the way JoinQr does and compare.
  const expected = qrcode(0, 'M');
  expected.addData(url);
  expected.make();
  await expect(img).toHaveAttribute('src', svgDataUrl(qrSvg(expected)));

  // Following the link opens this party's join form.
  await link.click();
  await expect(page).toHaveURL(url);
  await expect(page.getByRole('heading', { name: 'Join Party' })).toBeVisible();
  await expect(page.getByText(code, { exact: true })).toBeVisible();
});
