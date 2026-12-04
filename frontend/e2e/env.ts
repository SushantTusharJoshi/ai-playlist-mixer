// Where the browser smoke tests run: a local build of the site and a local backend, never production.
// E2E_BASE_URL (the site) and E2E_API_BASE (the backend) can move the ports; any host other than
// localhost or 127.0.0.1 stops the run before a browser opens.

const LOCAL_HOSTS = ['localhost', '127.0.0.1'];

export function isLocalHost(hostname: string): boolean {
  return LOCAL_HOSTS.indexOf(hostname) >= 0;
}

export function localOrigin(name: string, value: string): string {
  let url: URL;
  try { url = new URL(value); } catch { throw new Error(`${name} is not a URL: ${value}`); }
  if (url.protocol !== 'http:' || !isLocalHost(url.hostname) || !url.port) {
    throw new Error(`${name} must be http://localhost:<port> or http://127.0.0.1:<port>, got ${value}. The smoke tests never run against a deployed site or API.`);
  }
  return url.origin;
}

export const BASE_URL = localOrigin('E2E_BASE_URL', process.env.E2E_BASE_URL || 'http://127.0.0.1:3100');
export const API_BASE = localOrigin('E2E_API_BASE', process.env.E2E_API_BASE || 'http://127.0.0.1:8100');
