import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import type { ReactElement } from 'react';

import { AuthContext } from '../context/AuthContext';
import ActivityBeacon from '../components/layout/ActivityBeacon';
import AppInventorySync from '../components/layout/AppInventorySync';
import GuardWatch from '../components/layout/GuardWatch';
import PhoneUsageSync from '../components/layout/PhoneUsageSync';
import { api } from '../services/api';

const hoisted = vi.hoisted(() => ({
  postActivity: vi.fn().mockResolvedValue({ status: 'SUCCESS' }),
  phoneUsage: {
    hasAccess: vi.fn(),
    openSettings: vi.fn(),
    getToday: vi.fn(),
    getNight: vi.fn(),
  },
  guard: {
    status: vi.fn().mockResolvedValue({
      guardEnabled: false,
      deviceAdminActive: false,
      accessibilityActive: false,
      isDeviceOwner: false,
      screenPinned: false,
      managedMode: false,
    }),
  },
  platformName: 'android' as string,
  checkGuard: vi.fn().mockResolvedValue(undefined),
  syncAppInventory: vi.fn().mockResolvedValue(true),
  readReportingAccess: vi.fn().mockResolvedValue({ notifications: false, calls: false, sms: false, activity: null }),
  getDeviceKey: vi.fn().mockResolvedValue('device-key-0123456789'),
}));

vi.mock('../services/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../services/api')>()),
  api: { postActivity: hoisted.postActivity },
}));

vi.mock('../plugins/phoneUsage', () => ({ default: hoisted.phoneUsage }));
vi.mock('../plugins/guard', () => ({ default: hoisted.guard }));

vi.mock('@capacitor/core', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@capacitor/core')>()),
  Capacitor: {
    getPlatform: () => hoisted.platformName,
    // Keep storageGetSync on the localStorage path in tests; components here only use getPlatform().
    isNativePlatform: () => false,
  },
}));

vi.mock('../lib/guardWatch', () => ({ checkGuard: hoisted.checkGuard }));
vi.mock('../lib/appInventorySync', () => ({ syncAppInventory: hoisted.syncAppInventory }));
vi.mock('../lib/reportingAccess', () => ({
  CHECK_MS: 500,
  readReportingAccess: hoisted.readReportingAccess,
  within: async <T,>(promise: Promise<T>, _ms: number, fallback: T): Promise<T> => {
    try {
      return await promise;
    } catch {
      return fallback;
    }
  },
}));
vi.mock('../lib/deviceRegistration', () => ({ getDeviceKey: hoisted.getDeviceKey }));

function renderWithAuth(ui: ReactElement, user: Record<string, unknown> | null) {
  return render(<AuthContext.Provider value={{ user } as never}>{ui}</AuthContext.Provider>);
}

describe('external account UI sync guards', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    hoisted.platformName = 'android';
    hoisted.phoneUsage.hasAccess.mockResolvedValue({ granted: true });
    hoisted.phoneUsage.getToday.mockResolvedValue({
      millis: 3_600_000,
      firstUse: 1_700_000_000_000,
      lastUse: 1_700_004_000_000,
      sessions: 3,
    });
    hoisted.phoneUsage.getNight.mockResolvedValue({ since: 0, until: 0, intervals: [] });
    hoisted.guard.status.mockResolvedValue({
      guardEnabled: false,
      deviceAdminActive: false,
      accessibilityActive: false,
      isDeviceOwner: false,
      screenPinned: false,
      managedMode: false,
    });
    hoisted.readReportingAccess.mockResolvedValue({ notifications: false, calls: false, sms: false, activity: null });
    hoisted.getDeviceKey.mockResolvedValue('device-key-0123456789');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true }));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  describe('ActivityBeacon', () => {
    it('is suppressed for an external account even when signed in', async () => {
      localStorage.setItem('jarvis_api_key', 'test-key');
      renderWithAuth(
        <MemoryRouter initialEntries={['/notes']}>
          <ActivityBeacon />
        </MemoryRouter>,
        { username: 'ext-user', account_scope: 'external' },
      );

      // Give effects a chance to run; the beacon must stay quiet.
      await Promise.resolve();
      await Promise.resolve();
      expect(api.postActivity).not.toHaveBeenCalled();
    });

    it('posts normally for a family account', async () => {
      localStorage.setItem('jarvis_api_key', 'test-key');
      renderWithAuth(
        <MemoryRouter initialEntries={['/notes']}>
          <ActivityBeacon />
        </MemoryRouter>,
        { username: 'kid', account_scope: 'family' },
      );

      await vi.waitFor(() => expect(api.postActivity).toHaveBeenCalledTimes(1));
      expect(api.postActivity).toHaveBeenCalledWith({ feature: 'notes', item: '/notes', event: 'view' });
    });
  });

  describe('PhoneUsageSync', () => {
    it('is suppressed for an external account even on Android with permissions', async () => {
      localStorage.setItem('jarvis_api_key', 'test-key');
      hoisted.platformName = 'android';
      hoisted.phoneUsage.hasAccess.mockResolvedValue({ granted: true });

      renderWithAuth(<PhoneUsageSync />, { username: 'ext-user', account_scope: 'external' });

      await Promise.resolve();
      await Promise.resolve();
      expect(hoisted.phoneUsage.hasAccess).not.toHaveBeenCalled();
      expect(hoisted.phoneUsage.getToday).not.toHaveBeenCalled();
      expect(fetch).not.toHaveBeenCalled();
    });

    it('runs normally for a family account', async () => {
      localStorage.setItem('jarvis_api_key', 'test-key');
      hoisted.platformName = 'android';
      hoisted.phoneUsage.hasAccess.mockResolvedValue({ granted: true });

      renderWithAuth(<PhoneUsageSync />, { username: 'dad', account_scope: 'family' });

      await vi.waitFor(() => expect(fetch).toHaveBeenCalled());
      expect(hoisted.phoneUsage.hasAccess).toHaveBeenCalled();
      const usageCall = vi.mocked(fetch).mock.calls.find(([url]) => String(url).includes('/api/usage'));
      expect(usageCall).toBeTruthy();
      const body = JSON.parse(String((usageCall?.[1] as RequestInit).body));
      expect(body.millis).toBe(3_600_000);
      expect(body.source).toBe('phone');
    });
  });

  describe('AppInventorySync', () => {
    it('is suppressed for an external account even on Android as a minor', async () => {
      hoisted.platformName = 'android';
      renderWithAuth(<AppInventorySync />, { username: 'kid', is_minor: true, account_scope: 'external' });

      await Promise.resolve();
      await Promise.resolve();
      expect(hoisted.syncAppInventory).not.toHaveBeenCalled();
    });

    it('runs normally for a family minor account on Android', async () => {
      hoisted.platformName = 'android';
      renderWithAuth(<AppInventorySync />, { username: 'kid', is_minor: true, account_scope: 'family' });

      await vi.waitFor(() => expect(hoisted.syncAppInventory).toHaveBeenCalledWith('kid'));
    });
  });

  describe('GuardWatch', () => {
    it('is suppressed for an external account even on Android', async () => {
      hoisted.platformName = 'android';
      renderWithAuth(<GuardWatch />, { username: 'ext-user', account_scope: 'external' });

      await Promise.resolve();
      await Promise.resolve();
      expect(hoisted.checkGuard).not.toHaveBeenCalled();
    });

    it('runs normally for a family account on Android', async () => {
      hoisted.platformName = 'android';
      renderWithAuth(<GuardWatch />, { username: 'kid', account_scope: 'family' });

      await vi.waitFor(() => expect(hoisted.checkGuard).toHaveBeenCalledWith('kid'));
    });
  });
});
