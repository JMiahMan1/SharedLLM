import { inAppPath } from './noticeLink';

/**
 * The deep link a notification tap asked for, held across the reload an OTA
 * reset or an update install triggers (`CapacitorUpdater.reset()` / `set()`
 * destroy the JS context, so a pending open that has not been taken yet is lost
 * with it). The phone hands a tap to the plugin first (which consumes it) and to
 * the stashed copy second, so both spellings of the same arrival are covered.
 *
 * A hold is a single short-lived entry in localStorage; the WebView survives a
 * reload but not an in-memory variable, and a hold nobody takes is dropped by
 * the timestamp.
 */

const STASH_KEY = 'jarvis_pending_deep_link';
/** How long a hold may wait for the session (or the reload) it was meant for. */
const STASH_TTL_MS = 60_000;

interface StashedDeepLink {
  path: string;
  at: number;
}

function readStashedDeepLink(): StashedDeepLink | null {
  try {
    const raw = localStorage.getItem(STASH_KEY);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    const entry = parsed && typeof parsed === 'object' ? (parsed as Partial<StashedDeepLink>) : null;
    if (!entry || typeof entry.path !== 'string') return null;
    const at = typeof entry.at === 'number' ? entry.at : Date.now();
    return { path: entry.path, at };
  } catch {
    // Unreadable hold: treat as none rather than throw away the app.
    return null;
  }
}

/**
 * Remember where a tap wanted to go, for as long as the reload it may ride out.
 * Only an in-app address that is not the bare dashboard is worth a reload.
 */
export function stashPendingDeepLink(path: string): void {
  if (!inAppPath(path) || path === '/') return;
  try {
    localStorage.setItem(STASH_KEY, JSON.stringify({ path, at: Date.now() }));
  } catch {
    // Without storage the hold cannot persist; the in-memory `wanted` still can.
  }
}

/**
 * Take the held deep link: read, clear, and hand back the path when it is still
 * inside the app and younger than the hold window. Null when nothing is held,
 * when the address is no longer an in-app page, or when the hold expired.
 */
export function takeStashedDeepLink(now: number = Date.now()): string | null {
  let entry: StashedDeepLink | null = null;
  try {
    const raw = localStorage.getItem(STASH_KEY);
    if (raw) {
      const parsed: unknown = JSON.parse(raw);
      const candidate = parsed && typeof parsed === 'object' ? (parsed as Partial<StashedDeepLink>) : null;
      if (candidate && typeof candidate.path === 'string') {
        entry = { path: candidate.path, at: typeof candidate.at === 'number' ? candidate.at : Date.now() };
      }
      localStorage.removeItem(STASH_KEY);
    }
  } catch {
    return null;
  }
  if (!entry) return null;
  if (!inAppPath(entry.path) || entry.path === '/') return null;
  if (now - entry.at > STASH_TTL_MS) return null;
  return entry.path;
}

/** The in-app address this screen is on right now, query and hash included. */
export function peekCurrentLocationPath(): string | null {
  if (typeof window === 'undefined') return null;
  const path = `${window.location.pathname}${window.location.search}${window.location.hash}`;
  if (!inAppPath(path) || path === '/' || path === '/login') return null;
  return path;
}

/**
 * Before an update reloads the WebView (`CapacitorUpdater.reset()` / `set()`),
 * keep the deep link the person is heading to: whatever an unexpired hold still
 * has, else the address this screen is on. A reload then replays it instead of
 * dropping the tap onto the dashboard.
 */
export function preserveDeepLinkForReload(): void {
  const entry = readStashedDeepLink();
  const held = entry && entry.at + STASH_TTL_MS > Date.now() ? entry.path : null;
  if (held) return;
  const current = peekCurrentLocationPath();
  if (current) stashPendingDeepLink(current);
}
