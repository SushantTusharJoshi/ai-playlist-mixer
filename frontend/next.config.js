// Commit of this build, for a meta tag testers can read (never shown on the page). Vercel sets
// VERCEL_GIT_COMMIT_SHA on builds from its Git source; the Deploy frontend workflow builds on a runner
// and passes BUILD_COMMIT_SHA instead. Anything that is not a git sha is "unknown".
const rawCommit = (process.env.VERCEL_GIT_COMMIT_SHA || process.env.BUILD_COMMIT_SHA || '').trim().toLowerCase();
const siteCommit = /^[0-9a-f]{7,40}$/.test(rawCommit) ? rawCommit.slice(0, 7) : 'unknown';

/** @type {import('next').NextConfig} */
module.exports = {
  // Inlined at build time, so the value is the commit that was built, not the one a function runs on.
  env: { SITE_COMMIT: siteCommit },
  // Private party, host and admin pages also send a header, for crawlers that skip meta tags.
  async headers() {
    const noindex = [{ key: 'X-Robots-Tag', value: 'noindex, nofollow' }];
    return [
      { source: '/party/:path*', headers: noindex },
      { source: '/host/:path*', headers: noindex },
      { source: '/admin/:path*', headers: noindex },
    ];
  },
};
