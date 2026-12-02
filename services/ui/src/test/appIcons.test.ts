import { beforeEach, describe, expect, it, vi } from 'vitest';

const state = vi.hoisted(() => {
  const plugin = {
    list: vi.fn(async () => ({ sections: [] as unknown[] })),
    setEnabled: vi.fn(async () => ({ enabled: true })),
    pin: vi.fn(async () => ({ requested: true })),
  };
  return { platform: 'android', plugin, register: vi.fn(() => plugin) };
});

vi.mock('@capacitor/core', () => ({
  Capacitor: { getPlatform: () => state.platform },
  registerPlugin: state.register,
}));

import {
  appIconsSupported,
  listAppIcons,
  pinAppIcon,
  setAppIconEnabled,
} from '../lib/appIcons';

describe('appIcons', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    state.platform = 'android';
  });

  it('reads the drawer state from the Android plugin', async () => {
    const sections = [{ id: 'bible', label: 'Bible', enabled: true }];
    state.plugin.list.mockResolvedValue({ sections });

    await expect(listAppIcons()).resolves.toEqual(sections);
    expect(state.register).toHaveBeenCalledWith('JarvisAppIcons');
  });

  it('forwards a drawer switch to the plugin', async () => {
    await setAppIconEnabled('bible', false);
    expect(state.plugin.setEnabled).toHaveBeenCalledWith({ id: 'bible', enabled: false });
  });

  it('builds a home-screen pin through the plugin', async () => {
    await expect(pinAppIcon('games')).resolves.toBe(true);
    expect(state.plugin.pin).toHaveBeenCalledWith({ id: 'games' });
  });

  it('does nothing in a browser', async () => {
    state.platform = 'web';
    expect(appIconsSupported()).toBe(false);
    await expect(listAppIcons()).resolves.toEqual([]);
    await expect(pinAppIcon('bible')).resolves.toBe(false);
    await setAppIconEnabled('bible', true);
    expect(state.register).not.toHaveBeenCalled();
  });
});
