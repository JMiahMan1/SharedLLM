import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { stashPendingDeepLink, takeStashedDeepLink, peekCurrentLocationPath, preserveDeepLinkForReload } from './pendingDeepLink';

const STASH_KEY = 'jarvis_pending_deep_link';

describe('the pending deep link hold', () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => localStorage.clear());

  it('stashes an in-app path and takes it back', () => {
    expect(takeStashedDeepLink()).toBeNull();
    stashPendingDeepLink('/family?tab=games&play=family-orbit-guard');
    expect(takeStashedDeepLink()).toBe('/family?tab=games&play=family-orbit-guard');
    expect(takeStashedDeepLink()).toBeNull();
  });

  it('holds no address that is not an in-app page or is the bare dashboard', () => {
    stashPendingDeepLink('https://example.com/phish');
    stashPendingDeepLink('//evil.example/phish');
    stashPendingDeepLink('/');
    expect(takeStashedDeepLink()).toBeNull();
  });

  it('drops a hold that has gone stale', () => {
    stashPendingDeepLink('/family?tab=games');
    expect(takeStashedDeepLink(Date.now() + 61_000)).toBeNull();
  });

  it('peeks the in-app address this screen is on, query and hash included', () => {
    window.history.pushState({}, '', '/family?tab=games&play=family-orbit-guard');
    expect(peekCurrentLocationPath()).toBe('/family?tab=games&play=family-orbit-guard');
    window.history.pushState({}, '', '/');
    expect(peekCurrentLocationPath()).toBeNull();
    window.history.pushState({}, '', '/login');
    expect(peekCurrentLocationPath()).toBeNull();
  });

  it('keeps an unexpired hold instead of restashing the address being on', () => {
    stashPendingDeepLink('/family?tab=games');
    preserveDeepLinkForReload();
    expect(takeStashedDeepLink()).toBe('/family?tab=games');
  });

  it('stashes the address being on when nothing is held', () => {
    window.history.pushState({}, '', '/family?tab=games&play=family-orbit-guard');
    preserveDeepLinkForReload();
    expect(takeStashedDeepLink()).toBe('/family?tab=games&play=family-orbit-guard');
  });

  it('forgets the hold once it has been taken', () => {
    window.localStorage.setItem(STASH_KEY, JSON.stringify({ path: '/family?tab=games', at: Date.now() }));
    expect(takeStashedDeepLink()).toBe('/family?tab=games');
    expect(window.localStorage.getItem(STASH_KEY)).toBeNull();
  });
});
