import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * Regression test for the game notification deep-link delivery: an OTA reset
 * (a background APK auto-update, or a staged bundle applied) reloads the WebView
 * and used to drop the deep link a notification tap had just handed over, so the
 * person landed on the dashboard instead of the game they were heading to.
 */

const mocks = vi.hoisted(() => ({
  isNative: vi.fn(() => true),
  getInfo: vi.fn(async () => ({ build: '886' })),
  notifyAppReady: vi.fn(async () => undefined),
  reset: vi.fn(async () => undefined),
}));

vi.mock('@capacitor/core', () => ({
  Capacitor: { isNativePlatform: mocks.isNative },
  registerPlugin: vi.fn(),
}));
vi.mock('@capacitor/app', () => ({ App: { getInfo: mocks.getInfo } }));
vi.mock('@capgo/capacitor-updater', () => ({
  CapacitorUpdater: { notifyAppReady: mocks.notifyAppReady, reset: mocks.reset },
}));
vi.mock('../lib/serverUrl', () => ({ getServerOrigin: () => 'https://jarvis.example.com' }));

const LAST_BUILD_KEY = 'jarvis_last_native_build';

/** A /version.json response naming the SHA the running bundle really carries. */
const runningBundle = (gitSha: string) => ({
  ok: true,
  json: async () => ({ version: '1.5.2', gitSha }),
});

describe('initAppUpdater preserves a notification deep link across the reload', () => {
  beforeEach(() => {
    // The module has a module-level `isInitialized` guard, so re-import it fresh
    // for every test instead of letting the first run win.
    vi.resetModules();
    vi.clearAllMocks();
    vi.useFakeTimers();
    localStorage.clear();
    mocks.isNative.mockReturnValue(true);
    mocks.getInfo.mockResolvedValue({ build: '886' });
    mocks.notifyAppReady.mockResolvedValue(undefined);
    mocks.reset.mockResolvedValue(undefined);
    vi.stubGlobal('fetch', vi.fn(async () => runningBundle('aaaa1111')));
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('stashes the tapped game before resetting into the new APK', async () => {
    localStorage.setItem(LAST_BUILD_KEY, '885');
    window.history.pushState({}, '', '/family?tab=games&play=family-orbit-guard');

    const { initAppUpdater } = await import('./appUpdater');
    await initAppUpdater();

    expect(mocks.reset).toHaveBeenCalledWith({ toLastSuccessful: false });
    const { takeStashedDeepLink } = await import('./pendingDeepLink');
    expect(takeStashedDeepLink()).toBe('/family?tab=games&play=family-orbit-guard');
  });

  it('keeps a hold a reload must not drop', async () => {
    localStorage.setItem(LAST_BUILD_KEY, '885');
    window.localStorage.setItem('jarvis_pending_deep_link', JSON.stringify({ path: '/family?tab=games&play=family-orbit-guard', at: Date.now() }));

    const { initAppUpdater } = await import('./appUpdater');
    await initAppUpdater();

    expect(mocks.reset).toHaveBeenCalledWith({ toLastSuccessful: false });
    const { takeStashedDeepLink } = await import('./pendingDeepLink');
    expect(takeStashedDeepLink()).toBe('/family?tab=games&play=family-orbit-guard');
  });
});
