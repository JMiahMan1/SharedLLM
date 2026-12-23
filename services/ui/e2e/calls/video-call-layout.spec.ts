import { test, expect, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { expectNoHorizontalOverflow, expectTapTargets } from '../fixtures/layoutChecks';

const sizes = [
  { name: 'phone', width: 390, height: 844 },
  { name: 'tablet-portrait', width: 820, height: 1180 },
  { name: 'tablet-landscape', width: 1180, height: 820 },
  { name: 'desktop', width: 1440, height: 900 },
] as const;

/** True when the element is the topmost hit target at its visual centre. */
const isTopmostAtCenter = async (page: Page, selector: string) =>
  page.evaluate((s) => {
    const el = document.querySelector(s);
    if (!el) return { ok: false, reason: 'absent' };
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return { ok: false, reason: 'zero-size' };
    const t = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
    const ok = el === t || el.contains(t);
    const hit = t?.closest('[data-testid]')?.getAttribute('data-testid') || t?.tagName || 'none';
    return { ok, reason: ok ? 'topmost' : `covered-by:${hit}` };
  }, selector);

async function expectTopmost(page: Page, selector: string) {
  await expect.poll(async () => (await isTopmostAtCenter(page, selector)).ok, { timeout: 10000 }).toBe(true);
}

async function setupCall(page: Page, participantCount: 1 | 2) {
  await mockHome(page, 'admin');
  await mockHealth(page);
  await mockFamilyPages(page);

  const peers = [
    { id: 'a', username: 'robin', name: 'Robin', camera: true },
    { id: 'b', username: 'sam', name: 'Sam', camera: true },
  ].slice(0, participantCount);

  await page.route('**/api/communication/calls**', (r) => {
    const url = new URL(r.request().url());
    if (r.request().method() === 'PUT') return r.fulfill({ json: { ok: true } });
    if (url.pathname === '/api/communication/calls') {
      return r.fulfill({
        json: {
          calls: [{ token: 'r1', room: 'r1', name: 'Family', ringing: false, participants: [{ username: 'robin', name: 'Robin' }] }],
          device_drop_in: true,
          device_drop_in_video: false,
        },
      });
    }
    return r.fulfill({ json: { ringing: [] } });
  });

  await page.addInitScript(() => {
    const vid = (c: string, a: boolean) => {
      const v = document.createElement('canvas');
      v.width = 640; v.height = 480;
      const x = v.getContext('2d')!;
      setInterval(() => {
        x.fillStyle = c; x.fillRect(0, 0, 640, 480);
        x.fillStyle = '#fff'; x.fillRect(220, 140, 200, 200);
      }, 100);
      const s = v.captureStream(10);
      if (a) s.addTrack(new AudioContext().createMediaStreamDestination().stream.getAudioTracks()[0]);
      return s;
    };
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        enumerateDevices: async () => [],
        addEventListener() {},
        removeEventListener() {},
        getUserMedia: async (c: MediaStreamConstraints) => c.video ? vid('#0369a1', !!c.audio) : new AudioContext().createMediaStreamDestination().stream,
      },
    });
    const w = window as unknown as { pcs: { set(s: string): void }[]; RTCPeerConnection: unknown };
    w.pcs = [];
    w.RTCPeerConnection = class {
      signalingState = 'stable';
      connectionState = 'new';
      localDescription = null;
      remoteDescription = null;
      ontrack: ((e: unknown) => void) | null = null;
      onconnectionstatechange: (() => void) | null = null;
      constructor() {
        w.pcs.push(this);
        const i = w.pcs.length;
        setTimeout(() => {
          const s = vid(i % 2 ? '#c2410c' : '#15803d', true);
          s.getTracks().forEach((track) => this.ontrack?.({ track, streams: [s] }));
          this.set('connected');
        }, 300);
      }
      set(s: string) { this.connectionState = s; this.onconnectionstatechange?.(); }
      addTrack(track: unknown) { return { track, replaceTrack: async () => {} }; }
      getSenders() { return []; }
      removeTrack() {}
      getTransceivers() { return []; }
      addTransceiver() { return { sender: { replaceTrack: async () => {} } }; }
      async setLocalDescription() {}
      async setRemoteDescription() {}
      async addIceCandidate() {}
      async getStats() { return new Map(); }
      close() {}
    };
  });

  await page.routeWebSocket('**/api/communication/calls/ws**', (ws) => {
    ws.send(JSON.stringify({
      type: 'welcome',
      self: { id: 'me' },
      room: 'r1',
      name: 'Family',
      ice_servers: [],
      peers,
    }));
  });

  await page.goto('/');
  await page.getByTestId('call-banner').getByRole('button', { name: 'Join' }).click();
  await page.getByTestId('call-overlay').waitFor({ state: 'visible', timeout: 15000 });
  await page.getByTestId('call-main-stage').waitFor({ state: 'attached', timeout: 15000 });
  await expect.poll(async () => {
    const box = await page.getByTestId('call-main-stage').boundingBox();
    return (box?.width ?? 0) > 100 && (box?.height ?? 0) > 100;
  }, { timeout: 10000 }).toBe(true);
  await expect(page.getByTestId('call-status-pill')).toContainText(/Connected|Connecting/, { timeout: 10000 });
  // Turn camera on so the PiP (self view) and swap control render.
  await page.getByTestId('call-camera-toggle').click();
  await expect(page.getByTestId('call-local-pip')).toBeAttached({ timeout: 10000 });
  // Wait for controls to be visible (they show on camera-on).
  await expect(page.getByTestId('call-controls')).toHaveAttribute('data-visible', 'true', { timeout: 5000 });
}

async function verifyAllControlsTopmost(page: Page, participantCount: 1 | 2) {
  await expectTopmost(page, '[data-testid="call-hangup"]');
  await expectTopmost(page, '[data-testid="call-mute-toggle"]');
  await expectTopmost(page, '[data-testid="call-camera-toggle"]');
  await expectTopmost(page, '[data-testid="call-local-pip"]');
  await expectTopmost(page, '[data-testid^="call-swap-"]');
  if (participantCount > 1) {
    // Pin on main stage overlay (reachable above the control bar / stage layers).
    await expectTopmost(page, '[data-testid="call-main-stage-overlay"] [data-testid^="call-pin-"]');
    // Pin on a tile in the other-peers grid.
    await expectTopmost(page, '[data-testid="call-other-peers"] [data-testid^="call-pin-"]');
  }
}

for (const size of sizes) {
  test.describe(`video call layout @ ${size.name}`, () => {
    test.use({ viewport: { width: size.width, height: size.height } });

    test('controls reachable, stage fills viewport on small screens, desktop panel bounded', async ({ page }) => {
      test.setTimeout(120_000);
      await setupCall(page, 2);

      // Stage fills the screen on phone and tablet; desktop is a bounded floating panel.
      const stageBox = (await page.locator('[data-testid="call-main-stage"]').boundingBox())!;
      const overlayBox = (await page.locator('[data-testid="call-overlay"]').boundingBox())!;
      if (size.name !== 'desktop') {
        expect(stageBox.width).toBeGreaterThanOrEqual(size.width * 0.95);
        expect(stageBox.height).toBeGreaterThanOrEqual(size.height * 0.8);
        // The overlay itself fills the viewport on phone/tablet.
        expect(overlayBox.width).toBeGreaterThanOrEqual(size.width * 0.95);
        expect(overlayBox.height).toBeGreaterThanOrEqual(size.height * 0.9);
      } else {
        // Desktop: bounded panel so the page behind stays usable.
        expect(overlayBox.width).toBeLessThanOrEqual(560);
        expect(overlayBox.width).toBeGreaterThanOrEqual(320);
        // Panel does not cover the whole page width.
        expect(overlayBox.width).toBeLessThan(size.width - 40);
      }

      await expectNoHorizontalOverflow(page);
      await verifyAllControlsTopmost(page, 2);

      // Point 3: wait until the bar hides, tap the self view twice, then show the bar;
      // the self view and its swap button must not be covered by the hang-up button.
      await expect(page.getByTestId('call-controls')).toHaveAttribute('data-visible', 'false', { timeout: 8000 });
      const pip = page.getByTestId('call-local-pip');
      await pip.click();
      await pip.click();
      // Tap empty stage (not a button) to reveal controls.
      const stageForTap = (await page.getByTestId('call-main-stage').boundingBox())!;
      await page.mouse.click(stageForTap.x + stageForTap.width / 2, stageForTap.y + Math.min(80, stageForTap.height / 2));
      await expect(page.getByTestId('call-controls')).toHaveAttribute('data-visible', 'true', { timeout: 5000 });

      // After point 3 steps every control is still topmost at its centre.
      await verifyAllControlsTopmost(page, 2);

      // Reconnecting banner: one message, below header, fully visible, never overlaps header.
      await page.evaluate(() => (window as unknown as { pcs: { set(s: string): void }[] }).pcs[0].set('failed'));
      const banner = page.getByTestId('call-reconnecting-banner');
      await expect(banner).toBeVisible({ timeout: 5000 });
      await expect(banner).toContainText('Reconnecting');
      // No "Connecting..." during a reconnect (first-connect wording is "Connecting...").
      await expect(banner).not.toContainText('Connecting');
      const headerBox = (await page.locator('[data-testid="call-overlay"] header').boundingBox())!;
      const bannerBox = (await banner.boundingBox())!;
      expect(bannerBox.y).toBeGreaterThanOrEqual(headerBox.y + headerBox.height - 2);

      // Banner itself is the topmost element at its centre (not hidden behind header).
      await expectTopmost(page, '[data-testid="call-reconnecting-banner"] > div');

      await expectTapTargets(page.getByTestId('call-overlay'));
    });

    test('single peer: controls reachable and layout correct', async ({ page }) => {
      test.setTimeout(120_000);
      await setupCall(page, 1);

      const stageBox = (await page.locator('[data-testid="call-main-stage"]').boundingBox())!;
      const overlayBox = (await page.locator('[data-testid="call-overlay"]').boundingBox())!;
      if (size.name !== 'desktop') {
        expect(stageBox.width).toBeGreaterThanOrEqual(size.width * 0.95);
        expect(stageBox.height).toBeGreaterThanOrEqual(size.height * 0.8);
      } else {
        expect(overlayBox.width).toBeLessThanOrEqual(560);
        expect(overlayBox.width).toBeLessThan(size.width - 40);
      }

      await expectNoHorizontalOverflow(page);
      await verifyAllControlsTopmost(page, 1);
      await expectTapTargets(page.getByTestId('call-overlay'));
    });
  });
}
