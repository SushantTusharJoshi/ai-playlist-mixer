import './globals.css';
export const metadata = {
  title: 'AI Playlist Mixer', description: 'Fair party playlists powered by ML',
  // <meta name="build-commit">: the short commit of this build (next.config.js), "unknown" without one
  other: { 'build-commit': process.env.SITE_COMMIT || 'unknown' },
};
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (<html lang="en"><body suppressHydrationWarning>{children}</body></html>);
}
