/**
 * The typed bridge between the Jarvis React UI and the Windows desktop shell
 * (docs/WINDOWS_CLIENT_PLAN.md, "Native bridge contract (UI side)").
 *
 * The .NET/WebView2 shell injects `window.JarvisDesktopBridge` only into pages
 * it loaded itself, and it declares the origin it injected into
 * (`allowedOrigin`). The UI binds the bridge only when that declaration
 * matches the page's own origin, so a page that arrived from somewhere else
 * (or a plain browser, or the Android WebView) gets `null` and falls back to
 * the browser APIs it already uses. A malformed bridge binds as `null` too:
 * half a bridge must never look like a working one.
 *
 * Guard state is deliberately read-only: the type carries no way to set
 * policy, pause a rule, or touch the service (plan R2). The child's ask /
 * unlock requests go through the existing server APIs, never through this
 * bridge.
 */

/** What the child's PC tells the UI about Guard, read-only. */
export interface DesktopGuardStatus {
  /** True on a managed child PC (Guard installed and paired with the hub). */
  managed: boolean;
  /** A bedtime/school/limit lock is currently holding. */
  locked: boolean;
  /** Enforcement is paused by a parent (Pause). */
  paused: boolean;
  /** Minutes left in today's budget, when the PC knows. */
  remainingMinutes?: number;
  /** When the next scheduled lock lands (bedtime/school), ISO 8601. */
  nextLockAt?: string;
  /** True when an ask-for-time or unlock request is waiting on a parent. */
  askPending: boolean;
  /** Tamper reports Guard has raised on this PC (service stop, safe mode...). */
  tamper: string[];
}

export interface DesktopBridge {
  /** The page origin the shell injected this bridge for. Must match. */
  allowedOrigin: string;
  /** Minimal window controls (tray behavior is the shell's business). */
  window: {
    minimizeToTray(): void;
    openExternal(url: string): void;
  };
  /** Tokens live in Windows Credential Manager/DPAPI, not localStorage. */
  auth: {
    getToken(): Promise<string | null>;
    setToken(token: string): Promise<void>;
    clearToken(): Promise<void>;
  };
  /** Windows toasts from the push stream, with the app's privacy rules. */
  notifications: {
    permission(): Promise<'granted' | 'denied' | 'default'>;
  };
  /** Read-only Guard status; there is no setter on purpose (plan R2). */
  guard: {
    status(): Promise<DesktopGuardStatus>;
  };
  /** Suite identity and deep links (plan R19). */
  app: {
    platform: 'windows';
    clientVersion(): Promise<string>;
  };
}

declare global {
  interface Window {
    JarvisDesktopBridge?: Partial<DesktopBridge>;
  }
}

function isFunctions(obj: unknown, names: string[]): boolean {
  return typeof obj === 'object' && obj !== null && names.every((n) => typeof (obj as Record<string, unknown>)[n] === 'function');
}

/**
 * The injected bridge, or `null` outside the desktop shell.
 *
 * Fails closed twice over: the declared `allowedOrigin` has to equal the
 * page's origin, and every required namespace has to be fully present. Call
 * it after the shell's injection (navigation complete), not at module load.
 */
export function getDesktopBridge(win: Window = window): DesktopBridge | null {
  const candidate = win.JarvisDesktopBridge;
  if (!candidate || typeof candidate !== 'object') return null;
  if (!isFunctions(candidate.window, ['minimizeToTray', 'openExternal'])) return null;
  if (!isFunctions(candidate.auth, ['getToken', 'setToken', 'clearToken'])) return null;
  if (!isFunctions(candidate.notifications, ['permission'])) return null;
  if (!isFunctions(candidate.guard, ['status'])) return null;
  if (!candidate.app || candidate.app.platform !== 'windows' || typeof candidate.app.clientVersion !== 'function') return null;
  if (typeof candidate.allowedOrigin !== 'string' || candidate.allowedOrigin !== win.location.origin) return null;
  return candidate as DesktopBridge;
}

/** True only inside the hardened desktop shell (never in a browser or on Android). */
export function hasDesktopShell(): boolean {
  return getDesktopBridge() !== null;
}

/** Guard status for non-managed or non-desktop surfaces: an honest "no PC Guard". */
export const NO_GUARD_STATUS: DesktopGuardStatus = {
  managed: false,
  locked: false,
  paused: false,
  askPending: false,
  tamper: [],
};

/**
 * The child's read-only Guard status, wherever the UI runs.
 *
 * In the shell it comes from Guard through the bridge; on the web and Android
 * it is `NO_GUARD_STATUS` - a browser has no PC Guard to report, and saying
 * anything else would be a lie about the machine the page runs on.
 */
export async function readGuardStatus(): Promise<DesktopGuardStatus> {
  const bridge = getDesktopBridge();
  if (!bridge) return NO_GUARD_STATUS;
  try {
    return await bridge.guard.status();
  } catch {
    // Guard may be mid-update or the RPC may fail; report nothing rather
    // than inventing a state the service did not state.
    return NO_GUARD_STATUS;
  }
}
