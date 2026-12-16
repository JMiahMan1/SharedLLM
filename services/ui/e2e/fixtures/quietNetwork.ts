import type { Page, Request } from '@playwright/test';

/**
 * Start counting a page's requests, before page.goto. The returned function waits
 * until none has been open for `idleMs`.
 *
 * Playwright's own 'networkidle' never comes on a page with a map: the MapLibre
 * worker script stays an open request for as long as the worker lives. Worker
 * scripts are left out here; everything else must finish.
 */
export function trackNetwork(page: Page) {
  const open = new Set<Request>();
  const isWorker = (r: Request) => /-worker\.(m?js)(\?|$)/.test(new URL(r.url()).pathname + '?');
  page.on('request', (r) => { if (!isWorker(r)) open.add(r); });
  page.on('requestfinished', (r) => open.delete(r));
  page.on('requestfailed', (r) => open.delete(r));
  return async (idleMs = 500, timeoutMs = 15_000) => {
    const end = Date.now() + timeoutMs;
    let quietSince = Date.now();
    while (Date.now() < end) {
      if (open.size) quietSince = Date.now();
      else if (Date.now() - quietSince >= idleMs) return;
      await page.waitForTimeout(50);
    }
    throw new Error(`network never went quiet: ${[...open].map((r) => r.url()).join(', ')}`);
  };
}
