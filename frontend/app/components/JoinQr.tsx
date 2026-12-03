'use client';
import { useMemo } from 'react';
import qrcode from 'qrcode-generator';
import { qrSvg, svgDataUrl } from '@/lib/join-qr';

// QR code for the party join link, built on this device. The link stays visible as text under it,
// for guests who cannot scan and for screen readers.
export default function JoinQr({ url, code }: { url: string; code: string }) {
  const src = useMemo(() => {
    const qr = qrcode(0, 'M');  // smallest version that fits, medium error correction
    qr.addData(url);
    qr.make();
    return svgDataUrl(qrSvg(qr));
  }, [url]);

  return (
    <figure style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 16, margin: 0 }}>
      <img src={src} width={168} height={168} alt={`QR code that opens the join link for party ${code}`}
        style={{ borderRadius: 8, background: '#fff' }} />
      <figcaption style={{ flex: '1 1 200px', minWidth: 0, fontSize: 13, color: 'var(--tx2)' }}>
        <div style={{ marginBottom: 6 }}>Scan with a phone camera to join, or open this link:</div>
        <a href={url} className="qr-link" style={{ color: 'var(--tx)', wordBreak: 'break-all', fontFamily: 'monospace' }}>{url}</a>
      </figcaption>
    </figure>
  );
}
