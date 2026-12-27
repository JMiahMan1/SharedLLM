import { afterEach, describe, expect, it, vi } from 'vitest';

/** Loads the module again, as a build with these settings would. */
async function hooksIn(dev: boolean, forTests: string | undefined): Promise<boolean> {
  vi.resetModules();
  vi.stubEnv('DEV', dev);
  vi.stubEnv('VITE_TEST_HOOKS', forTests);
  return (await import('./testHooks')).TEST_HOOKS;
}

describe('the stand-ins of the browser tests', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.resetModules();
  });

  it('do not exist in the app the family gets', async () => {
    expect(await hooksIn(false, undefined)).toBe(false);
    expect(await hooksIn(false, '')).toBe(false);
    expect(await hooksIn(false, '0')).toBe(false);
  });

  it('exist on the development server and in a build made for the tests', async () => {
    expect(await hooksIn(true, undefined)).toBe(true);
    expect(await hooksIn(false, '1')).toBe(true);
  });
});
