import type { Locator, Page, TestInfo } from '@playwright/test';
import { controlsOffScreen } from './layoutChecks';
import { audit, isPhone } from './screenAudit';

/**
 * One screen of a page (the page itself, or a dialog, sheet or editor opened
 * on it), checked the way the family's phones see it: every folded section
 * opened, then the shared audit (44px targets on phones, no hard-clipped text,
 * nothing drawn past the card or dialog it sits in), no control past the edge
 * of the screen and no sideways page scroll. Findings are returned rather than
 * asserted, so one run reports every problem on every screen.
 */

/** Open every folded <details> under `scope` (clicking the summary, as a person would). */
export async function openAllDetails(scope: Locator): Promise<void> {
  for (let pass = 0; pass < 3; pass += 1) {
    const closed = await scope.locator('details:not([open]) > summary').all();
    if (!closed.length) return;
    for (const summary of closed) {
      if (await summary.isVisible().catch(() => false)) await summary.click({ timeout: 2000 }).catch(() => {});
    }
    await scope.page().waitForTimeout(150);
  }
}

/**
 * A finding the audit reports for a deliberate design, by screen and text. Each
 * entry says why; nothing goes here to make a real bug pass.
 */
export interface Allowed {
  where: RegExp;
  finding: RegExp;
  why: string;
}

/** Choice boxes that do not show all of the chosen words (a browser reports no overflow for them, so the words are measured). */
export async function cutChoices(scope: Locator): Promise<string[]> {
  return scope.evaluate((root) => [...root.querySelectorAll<HTMLSelectElement>('select')]
    .filter((el) => el.checkVisibility() && el.clientWidth && !el.closest('.sr-only'))
    .flatMap((el) => {
      const s = getComputedStyle(el);
      const text = el.selectedOptions[0]?.text.trim() ?? '';
      const room = el.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight);
      // The chosen words, set in the same width and type: do they need more height than the box has?
      const copy = document.createElement('div');
      copy.style.cssText = `position:absolute;visibility:hidden;width:${room}px;font:${s.font};letter-spacing:${s.letterSpacing};line-height:${s.lineHeight};white-space:${s.whiteSpace};overflow-wrap:${s.overflowWrap}`;
      copy.textContent = text;
      document.body.append(copy);
      const [wide, high] = [copy.scrollWidth, copy.offsetHeight];
      copy.remove();
      const height = el.clientHeight - parseFloat(s.paddingTop) - parseFloat(s.paddingBottom);
      return wide > room + 1 || high > height + 2 ? [`"${text}" needs ${wide}x${high}px, has ${Math.round(room)}x${Math.round(height)}px`] : [];
    }));
}

/** Every problem on one screen, each prefixed with `where`. */
export async function screenFindings(page: Page, scope: Locator, where: string, allowed: Allowed[] = []): Promise<string[]> {
  const f = await audit(scope, isPhone(page));
  const out = [
    ...f.small.map((s) => `${where}: under 44px: ${s}`),
    ...f.clipped.map((s) => `${where}: clipped: ${s}`),
    ...f.escaped.map((s) => `${where}: outside its card: ${s}`),
    ...(await controlsOffScreen(page)).map((s) => `${where}: off the screen: ${s}`),
  ];
  out.push(...(await cutChoices(scope)).map((s) => `${where}: choice cut: ${s}`));
  const o = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  if (o > 1) out.push(`${where}: the page scrolls sideways by ${o}px`);
  // When the screen under audit is a dialog, a card behind it (one with
  // backdrop-filter, say) must not paint over it: probe points across the
  // dialog's visible box and check document.elementFromPoint lands inside the
  // dialog. The dialog's own box must also sit fully inside the screen.
  const role = await scope.getAttribute('role').catch(() => null);
  // A panel that opens inside the page (no aria-modal) scrolls with it and is no window.
  const modal = await scope.getAttribute('aria-modal').catch(() => null);
  if (role === 'dialog' && modal === 'true') {
    out.push(...(await dialogCoverageFindings(page, scope, where)));
  }
  return out.filter((line) => !allowed.some((a) => a.where.test(where) && a.finding.test(line)));
}

/**
 * Cover findings for one dialog: points across the dialog's visible box where
 * document.elementFromPoint does not return the dialog or a descendant (it is
 * covered by something else), and the parts of its box that lie outside the
 * screen. The visible box is the intersection with the viewport, so a taller
 *-than-screen scrollable dialog is judged on what is actually showing.
 */
async function dialogCoverageFindings(page: Page, dialog: Locator, where: string): Promise<string[]> {
  return dialog.evaluate((el, where) => {
    const b = el.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const out: string[] = [];
    // The dialog box must be inside the screen: nothing of it hangs off any edge.
    if (b.left < -1 || b.top < -1 || b.right > vw + 1 || b.bottom > vh + 1) {
      out.push(`${where}: dialog box outside the screen (left ${Math.round(b.left)}, top ${Math.round(b.top)}, right ${Math.round(b.right)}, bottom ${Math.round(b.bottom)} of ${vw}x${vh})`);
      return out;
    }
    // Grid of probe points over the visible box: 5 across, 5 down, padding in
    // from the edges (corners round off; the centre of each cell is the probe).
    const w = b.width;
    const h = b.height;
    if (w < 8 || h < 8) return out;
    const pad = 12; // inside the curve of a 24px corner
    const xs = [b.left + pad, b.left + w / 4, b.left + w / 2, b.left + (3 * w) / 4, b.right - pad];
    const ys = [b.top + pad, b.top + h / 4, b.top + h / 2, b.top + (3 * h) / 4, b.bottom - pad];
    for (const y of ys) {
      for (const x of xs) {
        const top = document.elementFromPoint(x, y);
        if (!top) continue;
        if (top === el || el.contains(top)) continue;
        out.push(`${where}: covered by <${top.tagName.toLowerCase()}${top.id ? '#' + top.id : ''}> at (${Math.round(x)}, ${Math.round(y)})`);
      }
    }
    return out;
  }, where);
}


/** Wait for a dialog or sheet to stop moving (its slide-in or fade has finished). */
export async function settle(page: Page): Promise<void> {
  await page.waitForFunction(() => document.getAnimations().every((a) => a.playState !== 'running'), null, { timeout: 3000 })
    .catch(() => {});
  await page.waitForTimeout(150);
}

/** A screenshot for the report (and for looking at by eye). */
export async function shot(page: Page, info: TestInfo, name: string): Promise<void> {
  const projectName = info.project.name ?? 'unknown';
  const path = info.outputPath(`${name}-${projectName}.png`);
  await page.screenshot({ path });
  await info.attach(`${name} (${projectName})`, { path, contentType: 'image/png' });
}

/**
 * Answer the dev server's hot-reload socket and say nothing on it. A file saved
 * while a run is under way (another checkout's work, an editor) otherwise
 * reloads the page under a test, and an open dialog vanishes mid-check.
 */
export async function quietHotReload(page: Page): Promise<void> {
  await page.routeWebSocket((url) => url.pathname === '/' && url.searchParams.has('token'), () => {});
}
