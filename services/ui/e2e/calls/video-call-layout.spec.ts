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

/**
 * Returns true if the element at the center point is the element itself
 * or contains the topmost element at that point.
 */
const isTopmostAtCenter = async (page: Page, selector: string) =>
  page.evaluate((s) => {
    const el = document.querySelector(s);
    if (!el) return false;
    const r = el.getBoundingClientRect();
    const t = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
    return el === t || el.contains(t);
  }, selector);

for (const size of sizes) {
  test.describe.configure({ timeout: 120_000 });
  test.describe(`video call layout @ ${size.name}`, () => {
    test.use({ viewport: { width: size.width, height: size.height } });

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
        if (r.request().method() === 'PUT') {
          return r.fulfill({ json: { ok: true } });
        }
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
      // Wait for connection to settle (peer tracks arrive)
      await expect(page.getByTestId('call-status-pill')).toContainText(/Connected|Connecting/, { timeout: 10000 });
      await page.getByTestId('call-controls').getByRole('button', { name: /camera on|turn.*camera|video/i }).first().click();
      await expect(page.getByTestId('call-local-pip')).toBeAttached({ timeout: 10000 });
    }

    async function verifyControlsTopmost(page: Page, participantCount: 1 | 2) {
      // Verify every control is the topmost element at its centre
      await expect.poll(() => isTopmostAtCenter(page, '[data-testid="call-hangup"]')).toBe(true);
      await expect.poll(() => isTopmostAtCenter(page, '[data-testid="call-mute-toggle"]')).toBe(true);
      await expect.poll(() => isTopmostAtCenter(page, '[data-testid="call-camera-toggle"]')).toBe(true);
      await expect.poll(() => isTopmostAtCenter(page, '[data-testid="call-local-pip"]')).toBe(true);
      await expect.poll(() => isTopmostAtCenter(page, '[data-testid^="call-swap-"]')).toBe(true);
      if (participantCount > 1) {
        // Pin on stage overlay (shown when more than 1 peer)
        await expect.poll(() => isTopmostAtCenter(page, '[data-testid="call-main-stage-overlay"] [data-testid^="call-pin-"]')).toBe(true);
        // Pin on tile in the other-peers grid
        await expect.poll(() => isTopmostAtCenter(page, '[data-testid="call-other-peers"] [data-testid^="call-pin-"]')).toBe(true);
      }
    }

    test('all controls reachable, stage fills screen, desktop panel bounded', async ({ page }) => {
      await setupCall(page, 2);

      // Verify stage fills screen on phone/tablet
      if (size.name !== 'desktop') {
        const stageBox = await page.locator('[data-testid="call-main-stage"]').boundingBox();
        expect(stageBox?.width ?? 0).toBeGreaterThanOrEqual(size.width * 0.95);
        expect(stageBox?.height ?? 0).toBeGreaterThanOrEqual(size.height * 0.85);
      } else {
        // Desktop: panel should be bounded
        const overlayBox = await page.locator('[data-testid="call-overlay"]').boundingBox();
        expect(overlayBox?.width ?? 9999).toBeLessThanOrEqual(540);
      }

      // Verify no horizontal overflow
      await expectNoHorizontalOverflow(page);

      // Verify all controls are topmost at their centre
      await verifyControlsTopmost(page, 2);

      // Tap self view twice while controls hidden, then show controls - self view should not be covered
      await expect(page.getByTestId('call-controls')).toHaveAttribute('data-visible', 'false', { timeout: 8000 });
      const pip = page.getByTestId('call-local-pip');
      await pip.click();
      await pip.click();
      const overlayBox = (await page.getByTestId('call-overlay').boundingBox())!;
      await page.mouse.click(overlayBox.x + overlayBox.width / 2, overlayBox.y + overlayBox.height * 0.4);
      await expect(page.getByTestId('call-controls')).toHaveAttribute('data-visible', 'true', { timeout: 5000 });

      // Verify self view and swap button not covered by hang-up
      await expect(isTopmostAtCenter(page, '[data-testid="call-local-pip"]')).resolves.toBe(true);
      await expect(isTopmostAtCenter(page, '[data-testid^="call-swap-"]')).resolves.toBe(true);

      // Simulate reconnection
      await page.evaluate(() => (window as unknown as { pcs: { set(s: string): void }[] }).pcs[0].set('failed'));
      const banner = page.locator('[data-testid="call-reconnecting-banner"]');
      await expect(banner).toBeVisible({ timeout: 5000 });

      // Banner should not overlap header
      const header = page.locator('[data-testid="call-overlay"] header');
      const bannerBox = await banner.boundingBox();
      const headerBox = await header.boundingBox();
      expect(bannerBox?.y ?? 0).toBeGreaterThanOrEqual((headerBox?.y ?? 0) + (headerBox?.height ?? 0));

      // All controls should be reachable
      await expectTapTargets(page.getByTestId('call-overlay'));
    });

    test('single peer call works correctly', async ({ page }) => {
      await setupCall(page, 1);

      if (size.name !== 'desktop') {
        const stageBox = await page.locator('[data-testid="call-main-stage"]').boundingBox();
        expect(stageBox?.width ?? 0).toBeGreaterThanOrEqual(size.width * 0.95);
      } else {
        const overlayBox = await page.locator('[data-testid="call-overlay"]').boundingBox();
        expect(overlayBox?.width ?? 9999).toBeLessThanOrEqual(540);
      }

      await expectNoHorizontalOverflow(page);
      await verifyControlsTopmost(page, 1);
      await expectTapTargets(page.getByTestId('call-overlay'));
    });
  });
}