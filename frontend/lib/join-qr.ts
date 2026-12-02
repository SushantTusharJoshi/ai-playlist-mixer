// The party join link and its QR code. The QR is drawn in the browser (qrcode-generator, MIT,
// no network calls), so the join code is never sent to a QR service or any other third party.

// The link guests open: the same one the Share Link button copies.
export function joinUrl(origin: string, code: string): string {
  return `${origin.replace(/\/+$/, '')}/party/${encodeURIComponent(code)}`;
}

// What qrcode-generator returns after make(): a square of dark and light modules.
export interface QrMatrix {
  getModuleCount(): number;
  isDark(row: number, col: number): boolean;
}

// The QR as an SVG document: black modules on white with a quiet zone of `margin` modules on each
// side (scanners need it), whatever the page theme is.
export function qrSvg(m: QrMatrix, margin = 4): string {
  const n = m.getModuleCount();
  const size = n + 2 * margin;
  let d = '';
  for (let r = 0; r < n; r++) {
    for (let c = 0; c < n; c++) {
      if (m.isDark(r, c)) d += `M${c + margin} ${r + margin}h1v1h-1z`;
    }
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${size} ${size}" shape-rendering="crispEdges">`
    + `<rect width="${size}" height="${size}" fill="#fff"/><path d="${d}" fill="#000"/></svg>`;
}

// An <img> source for the SVG, so the page can give it real alt text.
export function svgDataUrl(svg: string): string {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}
