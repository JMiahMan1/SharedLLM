import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  getPlatform: vi.fn(() => 'android'),
  isPluginAvailable: vi.fn<(plugin: string) => boolean>(),
  registerPlugin: vi.fn(),
}));

vi.mock('@capacitor/core', () => ({
  Capacitor: {
    getPlatform: mocks.getPlatform,
    isPluginAvailable: mocks.isPluginAvailable,
  },
  registerPlugin: mocks.registerPlugin,
}));

import { photoBackupAvailable } from '../plugins/photoBackup';

/** Matches the Capacitor mock installed by e2e/fixtures/fakeAndroid.ts. */
const pluginsAvailable = (plugins: string[]) => {
  mocks.isPluginAvailable.mockImplementation((plugin: string) => plugins.includes(plugin));
};

describe('photoBackupAvailable', () => {
  beforeEach(() => {
    mocks.getPlatform.mockReturnValue('android');
    mocks.isPluginAvailable.mockImplementation(() => false);
  });

  it('is true on Android when the PhotoBackup plugin is available', () => {
    pluginsAvailable(['PhotoBackup']);
    expect(photoBackupAvailable()).toBe(true);
  });

  it('is false on an older Android app without the PhotoBackup plugin', () => {
    pluginsAvailable(['App', 'ShareTarget']);
    expect(photoBackupAvailable()).toBe(false);
  });

  it('is false outside Android even with the plugin registered', () => {
    pluginsAvailable(['PhotoBackup']);
    mocks.getPlatform.mockReturnValue('web');
    expect(photoBackupAvailable()).toBe(false);
  });
});
