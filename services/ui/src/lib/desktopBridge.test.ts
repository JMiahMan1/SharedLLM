import { afterEach, describe, expect, it, vi } from 'vitest';
import { NO_GUARD_STATUS, getDesktopBridge, hasDesktopShell, readGuardStatus } from './desktopBridge';

import type { DesktopBridge } from './desktopBridge';

/** A bridge as the .NET shell would inject it, for the page's own origin. */
function goodBridge(overrides: Partial<DesktopBridge> = {}): DesktopBridge {
  return {
    allowedOrigin: window.location.origin,
    window: { minimizeToTray: vi.fn(), openExternal: vi.fn() },
    auth: { getToken: vi.fn(async () => 'tok'), setToken: vi.fn(async () => undefined), clearToken: vi.fn(async () => undefined) },
    notifications: { permission: vi.fn(async () => 'granted' as const) },
    guard: { status: vi.fn(async () => ({ ...NO_GUARD_STATUS, managed: true, remainingMinutes: 42 })) },
    app: { platform: 'windows', clientVersion: vi.fn(async () => '0.3.0') },
    ...overrides,
  };
}

function inject(bridge: unknown): void {
  (window as { JarvisDesktopBridge?: unknown }).JarvisDesktopBridge = bridge;
}

describe('the desktop bridge binds only a complete, same-origin shell bridge', () => {
  afterEach(() => {
    delete (window as { JarvisDesktopBridge?: unknown }).JarvisDesktopBridge;
  });

  it('is absent in a plain browser (web fallback keeps working)', () => {
    expect(getDesktopBridge()).toBeNull();
    expect(hasDesktopShell()).toBe(false);
  });

  it('binds the shell bridge injected for this page', () => {
    inject(goodBridge());
    expect(hasDesktopShell()).toBe(true);
    expect(getDesktopBridge()?.window.minimizeToTray).toBeTypeOf('function');
  });

  it('refuses a bridge declared for another origin', () => {
    inject(goodBridge({ allowedOrigin: 'https://somewhere-else.example' }));
    expect(getDesktopBridge()).toBeNull();
  });

  it('refuses a bridge without the required origin declaration', () => {
    inject(goodBridge({ allowedOrigin: undefined as unknown as string }));
    expect(getDesktopBridge()).toBeNull();
  });

  it('refuses a half-injected bridge (missing auth)', () => {
    inject(goodBridge({ auth: undefined as unknown as DesktopBridge['auth'] }));
    expect(getDesktopBridge()).toBeNull();
  });

  it('refuses a bridge whose methods are not functions', () => {
    inject(goodBridge({ guard: { status: 'set me free' as unknown as DesktopBridge['guard']['status'] } }));
    expect(getDesktopBridge()).toBeNull();
  });

  it('refuses a bridge claiming another platform', () => {
    inject(goodBridge({ app: { platform: 'android' as 'windows', clientVersion: vi.fn(async () => '1') } }));
    expect(getDesktopBridge()).toBeNull();
  });
});

describe('readGuardStatus is read-only everywhere', () => {
  afterEach(() => {
    delete (window as { JarvisDesktopBridge?: unknown }).JarvisDesktopBridge;
  });

  it('reports honest "no PC Guard" outside the shell', async () => {
    expect(await readGuardStatus()).toEqual(NO_GUARD_STATUS);
  });

  it('reads the status the shell reports', async () => {
    inject(goodBridge());
    const status = await readGuardStatus();
    expect(status.managed).toBe(true);
    expect(status.remainingMinutes).toBe(42);
  });

  it('reports nothing rather than inventing a state when the RPC fails', async () => {
    inject(goodBridge({ guard: { status: vi.fn(async () => { throw new Error('service restarting'); }) } }));
    expect(await readGuardStatus()).toEqual(NO_GUARD_STATUS);
  });

  it('carries no way to change Guard policy from the UI', () => {
    // The contract is read-only on purpose (plan R2): the type has status()
    // and nothing else, and the bridge namespace only ever exposes that.
    inject(goodBridge());
    expect(Object.keys((getDesktopBridge() as DesktopBridge).guard)).toEqual(['status']);
  });
});
