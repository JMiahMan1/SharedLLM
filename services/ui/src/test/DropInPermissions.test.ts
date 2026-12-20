import { beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * Family Drop In is answered over SharedLLM's WebRTC call hub, so the device
 * asks only for the microphone: no phone/Telecom permission exists any more,
 * and a phone, tablet or desktop behaves the same way.
 */
const state = vi.hoisted(() => {
  const plugin = {
    status: vi.fn(async () => ({ active: false, overOtherApps: true, microphone: true })),
    requestCallPermissions: vi.fn(async () => ({ granted: true, microphone: true })),
    openOverlaySettings: vi.fn(async () => {}),
    ended: vi.fn(async () => {}),
    joined: vi.fn(async () => {}),
  };
  return { platform: 'android', plugin, register: vi.fn(() => plugin) };
});

vi.mock('@capacitor/core', () => ({
  Capacitor: { getPlatform: () => state.platform },
  registerPlugin: state.register,
}));

import { nativeDropInStatus, requestDropInPermissions } from '../lib/dropIn';

describe('drop-in permissions are microphone only', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    state.platform = 'android';
  });

  it('reports granted from the microphone alone and never asks for a phone permission', async () => {
    state.plugin.requestCallPermissions.mockResolvedValue({ granted: true, microphone: true });

    await expect(requestDropInPermissions()).resolves.toEqual({ granted: true, microphone: true });

    expect(state.plugin.requestCallPermissions).toHaveBeenCalledTimes(1);
    const answer = await state.plugin.requestCallPermissions();
    expect(answer).not.toHaveProperty('phone');
  });

  it('treats a refused microphone as not granted', async () => {
    state.plugin.requestCallPermissions.mockResolvedValue({ granted: false, microphone: false });

    await expect(requestDropInPermissions()).resolves.toEqual({ granted: false, microphone: false });
  });

  it('returns null when the native request fails', async () => {
    state.plugin.requestCallPermissions.mockRejectedValue(new Error('no activity'));

    await expect(requestDropInPermissions()).resolves.toBeNull();
  });

  it('reads the setup state (over other apps) without a phone permission', async () => {
    state.plugin.status.mockResolvedValue({ active: false, overOtherApps: false, microphone: true });

    await expect(nativeDropInStatus()).resolves.toEqual({ overOtherApps: false });
  });

  it('has no native plugin off Android, so every device uses the same web call', async () => {
    state.platform = 'web';

    await expect(requestDropInPermissions()).resolves.toBeNull();
    await expect(nativeDropInStatus()).resolves.toBeNull();
    expect(state.register).not.toHaveBeenCalled();
  });
});
