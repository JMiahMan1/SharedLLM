/**
 * Remember the last meaningful route so a remounted app shell returns to it.
 *
 * On a phone the operating system can kill the web view while the app sits in
 * the background (a system file picker is the classic case). When the activity
 * is rebuilt the app boots on its start path instead of the page the person
 * was using. Remembering the last route and restoring it on a bare start path
 * keeps that from throwing somebody out of what they were doing.
 */
const ROUTE_KEY = 'jarvis_last_route';

/** Routes that describe a state, not a destination: never remembered or restored. */
const EXCLUDED = new Set(['/login', '/guest', '/settings']);

function excluded(path: string): boolean {
  const base = path.replace(/\/+$/, '') || '/';
  if (EXCLUDED.has(base)) return true;
  return base.startsWith('/oauth');
}

/**
 * A URL that carries an action, not a place. ``?answer=<room>`` joins a call
 * the moment the page opens; remembering it would re-run the action on every
 * rebuilt web view, so such URLs are never remembered and never restored.
 */
function isActionUrl(parts: Array<string | undefined>): boolean {
  return parts.some((part) => typeof part === 'string' && part.includes('answer='));
}

export function rememberRoute(path: string, search: string, hash: string): void {
  try {
    if (excluded(path)) return;
    if (isActionUrl([search, hash])) return;
    if ((path.replace(/\/+$/, '') || '/') === '/' && !search && !hash) return;
    window.localStorage.setItem(ROUTE_KEY, `${path}${search}${hash}`);
  } catch {
    // Storage can be unavailable; remembering a route is best effort only.
  }
}

export function restoreBootRoute(): void {
  try {
    if ((window.location.pathname.replace(/\/+$/, '') || '/') !== '/') return;
    if (window.location.search || window.location.hash) return;
    const saved = window.localStorage.getItem(ROUTE_KEY);
    if (!saved || !saved.startsWith('/') || saved.startsWith('//')) return;
    if (isActionUrl([saved])) return;
    const base = saved.split(/[?#]/, 1)[0].replace(/\/+$/, '') || '/';
    if (base === '/' || excluded(base)) return;
    window.history.replaceState(null, '', saved);
  } catch {
    // Ignore: the boot falls through to the start path.
  }
}
