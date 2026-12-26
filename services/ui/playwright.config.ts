import { existsSync } from 'fs';
import { defineConfig, devices, type PlaywrightTestConfig } from '@playwright/test';

// Override per checkout (HERMETIC_PORT) when several run the suite at once:
// the dev server is reused, so a shared port would serve another checkout's code.
const HERMETIC_PORT = process.env.HERMETIC_PORT || '5179';
const HERMETIC_BASE_URL = `http://localhost:${HERMETIC_PORT}`;

// The media visual baselines are per-platform (`*-darwin.png`) and the fonts a
// Linux runner falls back to are not the ones they were captured with, so CI
// skips that one spec rather than comparing a Mac render with a Linux one.
const SKIP_VISUAL = process.env.SKIP_VISUAL === '1' ? '**/visual.spec.ts' : undefined;

// Common launch options for Chromium-based projects (no-sandbox not supported by WebKit)
const chromiumLaunchOptions = {
  launchOptions: {
    args: ['--no-sandbox', '--disable-dev-shm-usage'],
  },
};

const projects: PlaywrightTestConfig['projects'] = [
  {
    name: 'hermetic-desktop',
    grepInvert: /@live/,
    testIgnore: SKIP_VISUAL,
    fullyParallel: true,
    workers: 4,
    use: {
      ...devices['Desktop Chrome'],
      viewport: { width: 1440, height: 900 },
      baseURL: HERMETIC_BASE_URL,
      ...chromiumLaunchOptions,
    },
  },
  {
    name: 'hermetic-mobile',
    grepInvert: /@live/,
    testIgnore: SKIP_VISUAL,
    fullyParallel: true,
    workers: 4,
    use: {
      ...devices['Pixel 7'],
      baseURL: HERMETIC_BASE_URL,
      ...chromiumLaunchOptions,
    },
  },
  // Every UI change is checked at these sizes too: a small Android phone, and a
  // tablet both ways round. They run in Chromium (the only browser CI installs),
  // with a tablet's user agent so the app picks the shell it would on the device.
  // Every spec runs on every one of them: each page has to work at each size.
  {
    name: 'hermetic-small-phone',
    grepInvert: /@live/,
    testIgnore: SKIP_VISUAL,
    fullyParallel: true,
    workers: 4,
    use: {
      ...devices['Pixel 5'],
      viewport: { width: 360, height: 740 },
      baseURL: HERMETIC_BASE_URL,
      ...chromiumLaunchOptions,
    },
  },
  {
    name: 'hermetic-tablet-portrait',
    grepInvert: /@live/,
    testIgnore: SKIP_VISUAL,
    fullyParallel: true,
    workers: 4,
    use: {
      ...devices['iPad Pro 11'],
      browserName: 'chromium',
      viewport: { width: 820, height: 1180 },
      baseURL: HERMETIC_BASE_URL,
      ...chromiumLaunchOptions,
    },
  },
  {
    name: 'hermetic-tablet-landscape',
    grepInvert: /@live/,
    testIgnore: SKIP_VISUAL,
    fullyParallel: true,
    workers: 4,
    use: {
      ...devices['iPad Pro 11 landscape'],
      browserName: 'chromium',
      viewport: { width: 1180, height: 820 },
      baseURL: HERMETIC_BASE_URL,
      ...chromiumLaunchOptions,
    },
  },
  {
    name: 'hermetic-iphone',
    grepInvert: /@live/,
    testIgnore: SKIP_VISUAL,
    fullyParallel: true,
    workers: 4,
    use: {
      ...devices['iPhone 14'],
      browserName: 'chromium',
      baseURL: HERMETIC_BASE_URL,
      // WebKit's launcher rejects Chromium's --no-sandbox flag, and a
      // non-root user does not need it: override the shared launch args.
      launchOptions: { args: [] },
    },
  },
];

// The live project runs only against a server named at run time: LIVE=1 and
// UI_URL=<server>. There is no default address; without UI_URL it is skipped.
if (process.env.LIVE === '1') {
  if (process.env.UI_URL) {
    projects.push({
      name: 'live',
      grep: /@live/,
      use: {
        ...devices['Desktop Chrome'],
        baseURL: process.env.UI_URL,
        ...chromiumLaunchOptions,
      },
    });
  } else {
    console.warn('[playwright] LIVE=1 but UI_URL is not set: skipping the live project. Set UI_URL to the server under test.');
  }
}

// UI_SERVE=preview runs the suite against the production build (`vite build`
// first, then `vite preview` serves dist/), which is what the family runs on
// the web and in the Android app's OTA bundle. The dev server skips the build's
// CSS optimizer, so a stylesheet the optimizer rewrites only breaks the built
// app: lightningcss once dropped every unprefixed backdrop-filter.
const SERVE_PREVIEW = process.env.UI_SERVE === 'preview';
if (SERVE_PREVIEW && !existsSync(new URL('./dist/index.html', import.meta.url))) {
  throw new Error('UI_SERVE=preview needs a production build: run `npx vite build` first.');
}

export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  workers: 1,
  // On GitHub each failure is also written beside the run, so that whoever repairs it, a person or Curator, reads the reason.
  reporter: process.env.GITHUB_ACTIONS ? [['html'], ['github']] : 'html',
  webServer: {
    command: SERVE_PREVIEW
      ? `npx vite preview --port ${HERMETIC_PORT} --strictPort`
      : `npx vite --port ${HERMETIC_PORT} --strictPort`,
    url: HERMETIC_BASE_URL,
    // A dev server already on the port would quietly stand in for the build.
    reuseExistingServer: !SERVE_PREVIEW,
  },
  use: {
    baseURL: HERMETIC_BASE_URL,
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
  },
  projects,
});
