import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { rememberRoute, restoreBootRoute } from './routeMemory';

describe('route memory', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('remembers a meaningful route', () => {
    rememberRoute('/beloved', '?chat=abc', '#chat');
    expect(window.localStorage.getItem('jarvis_last_route')).toBe('/beloved?chat=abc#chat');
  });

  it('skips bare root, excluded routes, and oauth', () => {
    rememberRoute('/', '', '');
    rememberRoute('/login', '', '');
    rememberRoute('/settings', '', '');
    rememberRoute('/oauth/authorize', '?x=1', '');
    rememberRoute('/guest', '', '');
    expect(window.localStorage.getItem('jarvis_last_route')).toBeNull();
  });

  it('restores the remembered route when booting on the bare root', () => {
    window.localStorage.setItem('jarvis_last_route', '/beloved?chat=abc');
    const replaced = vi.fn();
    vi.stubGlobal('history', { replaceState: replaced });
    restoreBootRoute();
    expect(replaced).toHaveBeenCalledWith(null, '', '/beloved?chat=abc');
  });

  it('leaves a boot on a real deep link untouched', () => {
    window.history.replaceState(null, '', '/beloved?chat=abc');
    const replaced = vi.fn();
    vi.stubGlobal('history', { replaceState: replaced });
    restoreBootRoute();
    expect(replaced).not.toHaveBeenCalled();
  });

  it('never restores excluded or unsafe routes', () => {
    window.localStorage.setItem('jarvis_last_route', '/settings');
    const replaced = vi.fn();
    vi.stubGlobal('history', { replaceState: replaced });
    restoreBootRoute();
    expect(replaced).not.toHaveBeenCalled();

    window.localStorage.setItem('jarvis_last_route', '//evil.example.com');
    restoreBootRoute();
    expect(replaced).not.toHaveBeenCalled();
  });
});
