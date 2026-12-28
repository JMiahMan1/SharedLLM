import { beforeEach, describe, expect, it, vi } from 'vitest';

const isNativeMock = vi.fn(() => true);
const getAppFlavorMock = vi.fn(async () => 'full');
const launchCompanionAppMock = vi.fn<
  (opts: { flavor: string; route?: string }) => Promise<{ launched: boolean; packageName?: string }>
>(async () => ({ launched: true, packageName: 'com.jarvisos.app.beloved' }));

vi.mock('@capacitor/core', () => ({
  Capacitor: {
    isNativePlatform: () => isNativeMock(),
  },
}));

vi.mock('./appUpdater', () => ({
  getAppFlavor: () => getAppFlavorMock(),
}));

vi.mock('../plugins/deviceInfo', () => ({
  default: {
    launchCompanionApp: (opts: { flavor: string; route?: string }) => launchCompanionAppMock(opts),
  },
}));

import { companionFlavorForPath, tryLaunchCompanionApp } from './companionApp';

describe('companionApp', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    isNativeMock.mockReturnValue(true);
    getAppFlavorMock.mockResolvedValue('full');
    launchCompanionAppMock.mockResolvedValue({ launched: true, packageName: 'com.jarvisos.app.beloved' });
  });

  it('maps /beloved and /family routes without catching unrelated routes', () => {
    expect(companionFlavorForPath('/beloved')).toBe('beloved');
    expect(companionFlavorForPath('/family')).toBe('family');
    expect(companionFlavorForPath('/family/member/alex')).toBe('family');
    expect(companionFlavorForPath('/bible')).toBe('bible');
    expect(companionFlavorForPath('/bible/plan/1')).toBe('bible');
    expect(companionFlavorForPath('/family-circle')).toBeNull();
    expect(companionFlavorForPath('/devices')).toBeNull();
  });

  it('launches companion APK from full native app when installed', async () => {
    const launched = await tryLaunchCompanionApp('/beloved', '?tab=chat');
    expect(launched).toBe(true);
    expect(launchCompanionAppMock).toHaveBeenCalledWith({
      flavor: 'beloved',
      route: '/beloved?tab=chat',
    });
  });

  it('falls back to main app when companion APK is not installed', async () => {
    launchCompanionAppMock.mockResolvedValueOnce({ launched: false, packageName: 'com.jarvisos.app.family' });
    const launched = await tryLaunchCompanionApp('/family');
    expect(launched).toBe(false);
  });

  it('never launches on web or when already inside a companion flavor', async () => {
    isNativeMock.mockReturnValueOnce(false);
    expect(await tryLaunchCompanionApp('/beloved')).toBe(false);
    expect(launchCompanionAppMock).not.toHaveBeenCalled();

    getAppFlavorMock.mockResolvedValueOnce('beloved');
    expect(await tryLaunchCompanionApp('/beloved')).toBe(false);
    expect(launchCompanionAppMock).not.toHaveBeenCalled();
  });
});
