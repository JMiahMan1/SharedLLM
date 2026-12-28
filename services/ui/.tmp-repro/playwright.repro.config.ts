import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './specs',
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  webServer: {
    command: 'echo dev-server-already-running',
    url: 'http://localhost:5179',
    reuseExistingServer: true,
  },
  use: {
    ...devices['Pixel 5'],
    viewport: { width: 320, height: 740 },
    baseURL: 'http://localhost:5179',
    launchOptions: { args: ['--no-sandbox', '--disable-dev-shm-usage'] },
  },
});
