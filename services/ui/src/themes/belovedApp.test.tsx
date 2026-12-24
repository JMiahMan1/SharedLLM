import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const flavor = vi.hoisted(() => ({ name: 'full' }));
const api = vi.hoisted(() => ({ getUserTheme: vi.fn(), updateUserTheme: vi.fn() }));
vi.mock('../lib/appUpdater', () => ({ getAppFlavor: async () => flavor.name }));
vi.mock('../services/api', () => ({ api }));

import { useSiteTheme } from './siteTheme';

const phone = { dark: false, listeners: new Set<() => void>() };
const shown = () => document.documentElement.getAttribute('data-theme-id');

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem('jarvis_api_key', 'test-key');
  api.getUserTheme.mockReset().mockResolvedValue({ theme_id: 'tron', packs: [] });
  api.updateUserTheme.mockReset().mockResolvedValue({});
  phone.dark = false;
  phone.listeners.clear();
  vi.stubGlobal('matchMedia', () => ({
    get matches() { return phone.dark; },
    addEventListener: (_: string, fn: () => void) => phone.listeners.add(fn),
    removeEventListener: (_: string, fn: () => void) => phone.listeners.delete(fn),
  }));
});

describe('the theme of Beloved', () => {
  it('inside Jarvis OS is the Jarvis theme', async () => {
    flavor.name = 'full';
    renderHook(() => useSiteTheme());
    await waitFor(() => expect(shown()).toBe('tron'));
  });

  it('installed on its own follows the phone, not the Jarvis theme', async () => {
    flavor.name = 'beloved';
    localStorage.setItem('jarvis_site_theme_id', 'tron');
    renderHook(() => useSiteTheme());
    await waitFor(() => expect(shown()).toBe('beloved-day'));
    phone.dark = true;
    act(() => phone.listeners.forEach((fn) => fn()));
    expect(shown()).toBe('beloved-night');
    expect(api.getUserTheme).not.toHaveBeenCalled();
  });

  it('keeps a theme picked in the Beloved app there, away from the account', async () => {
    flavor.name = 'beloved';
    const first = renderHook(() => useSiteTheme());
    await waitFor(() => expect(first.result.current.ready).toBe(true));
    await act(async () => { await first.result.current.setSiteTheme('porcelain'); });
    expect(api.updateUserTheme).not.toHaveBeenCalled();
    first.unmount();
    renderHook(() => useSiteTheme());
    await waitFor(() => expect(shown()).toBe('porcelain'));
  });
});
