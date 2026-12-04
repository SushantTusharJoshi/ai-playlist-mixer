// End-of-night rating: one tap per guest, host-only totals (proposal "80% satisfaction"). Run with `npm test`.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { RATING_VALUES, SATISFIED_FROM, ratingSummary } from './rating.ts';
import { rateErrorMessage } from './errors.ts';

const app = join(dirname(fileURLToPath(import.meta.url)), '..', 'app');
const guest = readFileSync(join(app, 'party', '[code]', 'page.tsx'), 'utf8');
const host = readFileSync(join(app, 'host', '[code]', 'page.tsx'), 'utf8');
const backend = readFileSync(join(app, '..', '..', 'backend', 'app', 'main.py'), 'utf8');

test('the scale is 1 to 5 and satisfied starts at 4, the same as the server', () => {
  assert.deepEqual([...RATING_VALUES], [1, 2, 3, 4, 5]);
  assert.equal(SATISFIED_FROM, 4);
  assert.match(backend, /^SATISFIED_FROM = 4$/m);
});

test('the host line gives the count and the share satisfied', () => {
  assert.equal(ratingSummary({ rated: 5, satisfied: 3, share_satisfied: 0.6, guests: 6 }), '5 ratings, 3 satisfied (60%)');
  assert.equal(ratingSummary({ rated: 1, satisfied: 1, share_satisfied: 1, guests: 0 }), '1 rating, 1 satisfied (100%)');
  assert.equal(ratingSummary({ rated: 3, satisfied: 2, share_satisfied: 0.6667, guests: 3 }), '3 ratings, 2 satisfied (67%)');
  for (const junk of [null, undefined, {}, 'x', { rated: 0, satisfied: 0 }, { rated: 2, satisfied: 3 }, { rated: -1, satisfied: 0 }]) {
    assert.equal(ratingSummary(junk), 'No ratings yet');
  }
});

test('a refused rating shows the server reason or a plain sentence', () => {
  const err = (detail: string) => new Error(JSON.stringify({ detail }));
  assert.equal(rateErrorMessage(err('You already gave that rating')), 'You already gave that rating');
  assert.equal(rateErrorMessage(err('You have changed your rating too many times')), 'You have changed your rating too many times');
  assert.equal(rateErrorMessage(err('Join the party first')), 'Your seat was not found. Reload the page to join again.');
  assert.equal(rateErrorMessage(new Error('')), 'Could not save your rating. Check your connection and try again.');
});

test('the guest page rates with its own seat key, one tap per number, and reads back only its own rating', () => {
  assert.match(guest, /api\(`\/party\/\$\{code\}\/rate`, \{ method: 'POST', headers: \{ 'X-User-Key': userKey \}, body: JSON\.stringify\(\{ value: v \}\) \}\)/);
  assert.match(guest, /api\(`\/party\/\$\{code\}\/my-rating`, \{ headers: \{ 'X-User-Key': userKey \} \}\)/);
  assert.match(guest, /\{RATING_VALUES\.map\(v => \(\n\s*<button key=\{v\} className=\{`btn [^\n]*aria-pressed=\{myRating === v\}/);
  assert.match(guest, /onClick=\{\(\) => rate\(v\)\}/);
  assert.match(guest, /if \(myRating === v\) return;/);  // the same tap again sends nothing
  assert.doesNotMatch(guest, /\/ratings`/);  // the totals are host only
  // leaving forgets the rating on this page, like the key
  assert.match(guest, /setUserKey\(''\);[^\n]*setMyRating\(null\);/);
});

test('the host page reads the totals with the host key and shows the count and share satisfied', () => {
  assert.match(host, /api\(`\/party\/\$\{code\}\/ratings`, \{ headers: hostHeaders\(code\) \}\)/);
  assert.match(host, /if \(!isHost\) return;\n\s*const load = /);
  assert.match(host, /setInterval\(load, RATINGS_INTERVAL_MS\)/);
  assert.match(host, /\{isHost && ratings !== null && <p[^\n]*title="Satisfied means a 4 or a 5 out of 5">End-of-night ratings: \{ratingSummary\(ratings\)\}<\/p>\}/);
  assert.doesNotMatch(host, /\/rate`/);  // the host does not rate
});
