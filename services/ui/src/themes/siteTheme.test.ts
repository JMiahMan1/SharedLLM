import { describe, expect, it, beforeEach, vi } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import {
  applySiteTheme,
  clearSiteTheme,
  siteThemeCssVars,
  useSiteTheme,
} from './siteTheme';
import { themeRegistry } from './registry';
import { createThemePackage, createThemePack, serializeThemePack } from './types';

vi.mock('../services/api', () => {
  let themeId = 'bloom';
  let packs: unknown[] = [];
  return {
    api: {
      getUserTheme: vi.fn(async () => ({
        theme_id: themeId,
        packs,
      })),
      updateUserTheme: vi.fn(async (body: { theme_id?: string; packs?: unknown[] }) => {
        if (body?.theme_id) themeId = body.theme_id;
        if (body?.packs) packs = body.packs;
        return {
          status: 'SUCCESS',
          theme_id: themeId,
          packs,
        };
      }),
      __reset: () => {
        themeId = 'bloom';
        packs = [];
      },
    },
  };
});

// Import after mock so useSiteTheme sees mocked api
import { api } from '../services/api';

describe('site theme application', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('jarvis_api_key', 'test-token');
    document.documentElement.removeAttribute('data-theme-id');
    document.documentElement.removeAttribute('data-site-theme-active');
    document.documentElement.removeAttribute('style');
    vi.mocked(api.getUserTheme).mockResolvedValue({ theme_id: 'bloom', packs: [] });
    vi.mocked(api.updateUserTheme).mockClear();
  });

  it('maps pack tokens to site CSS vars (shared with widgets)', () => {
    const theme = themeRegistry.resolveTheme('bloom');
    const vars = siteThemeCssVars(theme.tokens);
    expect(vars['--ht-bg']).toBe(theme.tokens.bg);
    expect(vars['--color-bg-base']).toBe(theme.tokens.bg);
    expect(vars['--site-accent']).toBe(theme.tokens.accent);
    expect(vars['--color-border-strong']).toBe(theme.tokens.accent);
  });

  it('applySiteTheme sets root CSS vars and data-theme-id', () => {
    const resolved = applySiteTheme('neon');
    expect(resolved).toBe('neon');
    const root = document.documentElement;
    expect(root.getAttribute('data-theme-id')).toBe('neon');
    expect(root.getAttribute('data-site-theme-active')).toBe('1');
    const neon = themeRegistry.resolveTheme('neon');
    expect(root.style.getPropertyValue('--color-bg-base')).toBe(neon.tokens.bg);
    expect(root.style.getPropertyValue('--ht-accent')).toBe(neon.tokens.accent);
  });

  it('reflects the theme scheme on the document (light vs dark)', () => {
    const root = document.documentElement;
    applySiteTheme('clean-athletic');
    expect(root.getAttribute('data-theme-scheme')).toBe('light');
    expect(root.style.colorScheme).toBe('light');
    expect(root.classList.contains('dark')).toBe(false);
    expect(document.body.classList.contains('day-mode')).toBe(true);

    applySiteTheme('aurora');
    expect(root.getAttribute('data-theme-scheme')).toBe('dark');
    expect(root.classList.contains('dark')).toBe(true);
    expect(document.body.classList.contains('night-mode')).toBe(true);
    expect(document.body.classList.contains('day-mode')).toBe(false);
  });

  it('falls back to aurora when theme id is unknown', () => {
    const resolved = applySiteTheme('missing-theme-xyz');
    expect(resolved).toBe('aurora');
    expect(document.documentElement.getAttribute('data-theme-id')).toBe('aurora');
  });

  it('clearSiteTheme removes dynamic vars', () => {
    applySiteTheme('tron');
    clearSiteTheme();
    expect(document.documentElement.style.getPropertyValue('--color-bg-base')).toBe('');
    expect(document.documentElement.hasAttribute('data-site-theme-active')).toBe(false);
  });

  it('writes a boot cache with the id, scheme and exactly the applied vars', () => {
    applySiteTheme('neon');
    const cached = JSON.parse(localStorage.getItem('jarvis_site_theme_boot') || 'null') as
      | { id: string; scheme: string; vars: Record<string, string> }
      | null;
    expect(cached).toBeTruthy();
    expect(cached!.id).toBe('neon');
    expect(cached!.scheme).toBe('dark');
    // Every cached var must be on the root, and the root must hold exactly
    // those vars: index.html replays this object verbatim before first paint.
    const root = document.documentElement;
    for (const [key, value] of Object.entries(cached!.vars)) {
      expect(root.style.getPropertyValue(key)).toBe(value);
    }
    expect(root.style.getPropertyValue('--color-bg-base')).toBe(
      themeRegistry.resolveTheme('neon').tokens.bg
    );
    // The synchronous choice, for the boot script and useSiteTheme's first read.
    expect(localStorage.getItem('jarvis_site_theme_id')).toBe('neon');

    // Light scheme themes record scheme "light" the same way.
    applySiteTheme('clean-athletic');
    const light = JSON.parse(localStorage.getItem('jarvis_site_theme_boot') || 'null') as
      | { id: string; scheme: string }
      | null;
    expect(light!.id).toBe('clean-athletic');
    expect(light!.scheme).toBe('light');
  });

  it('still applies the theme when localStorage blocks writes (quota, private mode)', () => {
    const spy = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('QuotaExceededError');
    });
    try {
      expect(() => applySiteTheme('neon')).not.toThrow();
      // The root is themed for this session regardless of the failed writes.
      expect(document.documentElement.getAttribute('data-theme-id')).toBe('neon');
      expect(document.documentElement.style.getPropertyValue('--color-bg-base')).toBe(
        themeRegistry.resolveTheme('neon').tokens.bg
      );
    } finally {
      spy.mockRestore();
    }
  });
});

describe('useSiteTheme', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('jarvis_api_key', 'test-token');
    document.documentElement.removeAttribute('data-theme-id');
    document.documentElement.removeAttribute('data-site-theme-active');
    document.documentElement.removeAttribute('style');
    vi.mocked(api.getUserTheme).mockResolvedValue({ theme_id: 'bloom', packs: [] });
    vi.mocked(api.updateUserTheme).mockClear();
  });

  it('loads theme from server and applies it', async () => {
    const { result } = renderHook(() => useSiteTheme());
    await waitFor(() => expect(result.current.ready).toBe(true));
    expect(result.current.themeId).toBe('bloom');
    expect(document.documentElement.getAttribute('data-theme-id')).toBe('bloom');
    expect(localStorage.getItem('jarvis_site_theme_id')).toBe('bloom');
  });

  it('setSiteTheme applies locally and persists to server', async () => {
    const { result } = renderHook(() => useSiteTheme());
    await waitFor(() => expect(result.current.ready).toBe(true));

    await act(async () => {
      const id = await result.current.setSiteTheme('clean-athletic');
      expect(id).toBe('clean-athletic');
    });

    expect(result.current.themeId).toBe('clean-athletic');
    expect(document.documentElement.getAttribute('data-theme-id')).toBe('clean-athletic');
    expect(api.updateUserTheme).toHaveBeenCalledWith({ theme_id: 'clean-athletic' });
  });

  it('does not call the theme API when there is no session', async () => {
    localStorage.removeItem('jarvis_api_key');
    vi.mocked(api.getUserTheme).mockClear();

    const { result } = renderHook(() => useSiteTheme());
    await waitFor(() => expect(result.current.ready).toBe(true));

    // A pre-auth 401 from this call would otherwise clear the session and
    // bounce the app to /login on every cold start.
    expect(api.getUserTheme).not.toHaveBeenCalled();
    expect(localStorage.getItem('jarvis_api_key')).toBeNull();
    expect(document.documentElement.getAttribute('data-theme-id')).toBe('aurora');
  });

  it('continues when server theme fetch fails (local-only)', async () => {
    vi.mocked(api.getUserTheme).mockRejectedValueOnce(new Error('offline'));
    localStorage.setItem('jarvis_site_theme_id', 'iron');
    const { result } = renderHook(() => useSiteTheme());
    await waitFor(() => expect(result.current.ready).toBe(true));
    expect(result.current.themeId).toBe('iron');
    expect(document.documentElement.getAttribute('data-theme-id')).toBe('iron');
  });

  it('applies the cached theme before the server answers, and keeps it when the server agrees', async () => {
    localStorage.setItem('jarvis_site_theme_id', 'iron');
    let resolveTheme!: (pref: { theme_id: string; packs: unknown[] }) => void;
    vi.mocked(api.getUserTheme).mockImplementation(
      () => new Promise((resolve) => { resolveTheme = resolve; })
    );

    const { result } = renderHook(() => useSiteTheme());

    // Not ready, but the cached theme is already on the root: the server round
    // trip must not hold the user's theme hostage.
    await waitFor(() =>
      expect(document.documentElement.getAttribute('data-theme-id')).toBe('iron')
    );
    expect(result.current.ready).toBe(false);
    const iron = themeRegistry.resolveTheme('iron');
    expect(document.documentElement.style.getPropertyValue('--color-bg-base')).toBe(iron.tokens.bg);

    // The server agrees with the cache: no re-apply needed.
    await act(async () => {
      resolveTheme({ theme_id: 'iron', packs: [] });
    });
    await waitFor(() => expect(result.current.ready).toBe(true));
    expect(document.documentElement.getAttribute('data-theme-id')).toBe('iron');
  });

  it('re-applies once the server answers with a different theme', async () => {
    localStorage.setItem('jarvis_site_theme_id', 'iron');
    let resolveTheme!: (pref: { theme_id: string; packs: unknown[] }) => void;
    vi.mocked(api.getUserTheme).mockImplementation(
      () => new Promise((resolve) => { resolveTheme = resolve; })
    );

    const { result } = renderHook(() => useSiteTheme());
    await waitFor(() =>
      expect(document.documentElement.getAttribute('data-theme-id')).toBe('iron')
    );

    // The server's choice wins once it arrives.
    await act(async () => {
      resolveTheme({ theme_id: 'neon', packs: [] });
    });
    await waitFor(() =>
      expect(document.documentElement.getAttribute('data-theme-id')).toBe('neon')
    );
    expect(result.current.themeId).toBe('neon');
    expect(localStorage.getItem('jarvis_site_theme_boot')).toBeTruthy();
    const cached = JSON.parse(localStorage.getItem('jarvis_site_theme_boot') || 'null') as
      | { id: string }
      | null;
    expect(cached!.id).toBe('neon');
  });

  it('hydrates user packs from server and syncs local packs back', async () => {
    const pack = createThemePack('server-pack', 'Server Pack');
    pack.themes = [
      createThemePackage('server-teal', 'Teal', {
        bg: '#042F2E',
        text: '#ECFEFF',
        accent: '#14B8A6',
      }),
    ];
    vi.mocked(api.getUserTheme).mockResolvedValue({
      theme_id: 'server-teal',
      packs: [JSON.parse(serializeThemePack(pack))],
    });

    const { result } = renderHook(() => useSiteTheme());
    await waitFor(() => expect(result.current.ready).toBe(true));
    expect(themeRegistry.getPack('server-pack')).toBeTruthy();
    expect(result.current.themeId).toBe('server-teal');
    expect(document.documentElement.getAttribute('data-theme-id')).toBe('server-teal');

    const localPack = createThemePack('local-sync-pack', 'Local Sync');
    localPack.themes = [
      createThemePackage('local-sync-theme', 'Local', {
        bg: '#111111',
        text: '#EEEEEE',
        accent: '#00FFCC',
      }),
    ];
    themeRegistry.importPackJson(serializeThemePack(localPack));

    await act(async () => {
      const ok = await result.current.syncPacksToServer();
      expect(ok).toBe(true);
    });

    expect(api.updateUserTheme).toHaveBeenCalledWith(
      expect.objectContaining({
        theme_id: 'server-teal',
        packs: expect.arrayContaining([
          expect.objectContaining({ id: 'local-sync-pack' }),
        ]),
      })
    );
  });
});
