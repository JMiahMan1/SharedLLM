import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import Settings from '../pages/Settings';
import { renderWithProviders } from './render';

const mocks = vi.hoisted(() => ({
  checkApkUpdate: vi.fn(),
  checkForAppUpdates: vi.fn(),
  downloadAndInstallApk: vi.fn(),
  downloadApkWithProgress: vi.fn(),
  installVerifiedApk: vi.fn(),
  getApkInstallPermission: vi.fn(),
  hasVerifiedInstallFlow: vi.fn(),
  openApkInstallSettings: vi.fn(),
  getRunningVersion: vi.fn(),
  updateNeedsOk: vi.fn(),
  playProtectBlockedUpdate: vi.fn(),
  openPlayProtectSettings: vi.fn(),
  native: true,
}));

// The APK flow is the Android app's; in a browser the notice is a plain link.
vi.mock('@capacitor/core', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@capacitor/core')>();
  return { ...actual, Capacitor: { ...actual.Capacitor, isNativePlatform: () => mocks.native } };
});

vi.mock('../lib/appUpdater', async (importOriginal) => ({
  // The real label formatter: Settings renders the running build through it.
  buildLabel: (await importOriginal<typeof import('../lib/appUpdater')>()).buildLabel,
  getAppFlavor: async () => 'web',
  checkApkUpdate: mocks.checkApkUpdate,
  checkForAppUpdates: mocks.checkForAppUpdates,
  downloadAndInstallApk: mocks.downloadAndInstallApk,
  downloadApkWithProgress: mocks.downloadApkWithProgress,
  installVerifiedApk: mocks.installVerifiedApk,
  getApkInstallPermission: mocks.getApkInstallPermission,
  hasVerifiedInstallFlow: mocks.hasVerifiedInstallFlow,
  openApkInstallSettings: mocks.openApkInstallSettings,
  getRunningVersion: mocks.getRunningVersion,
  updateNeedsOk: mocks.updateNeedsOk,
  playProtectBlockedUpdate: mocks.playProtectBlockedUpdate,
  openPlayProtectSettings: mocks.openPlayProtectSettings,
}));

const SHA = 'a'.repeat(64);

/**
 * Wait for the notice, then for the verified-download controls.
 *
 * The notice's buttons only exist once three async effects have settled
 * (version probe, install-permission probe, feature probe), so a bare
 * findBy races them and fails intermittently under full-suite parallelism.
 * Gating on the notice first, then allowing longer, is what makes it stable.
 */
/**
 * Wait for a control inside the notice.
 *
 * The notice's buttons only exist once three async effects have settled
 * (version probe, install-permission probe, feature probe), so a bare findBy
 * races them and fails intermittently under full-suite parallelism. Gating on
 * the notice first is what makes it stable.
 *
 * The per-query timeout is deliberately well under the 20s test timeout
 * (vite.config.ts): a query that waits longer than the test can survive just
 * reports a bare "test timed out" with no hint about what was missing. 2s was
 * too tight for Settings to settle while the whole suite runs in parallel.
 */
const CONTROL_TIMEOUT_MS = 8000;

async function findControl(testId: string) {
  await screen.findByTestId('apk-update-notice', undefined, { timeout: CONTROL_TIMEOUT_MS });
  return screen.findByTestId(testId, undefined, { timeout: CONTROL_TIMEOUT_MS });
}

/** The same, for a control matched by accessible name and role. */
async function findControlByName(name: RegExp, role: 'button' | 'link' = 'button') {
  // Inside the notice: Settings also has a permanent "Allow updates" row.
  const notice = await screen.findByTestId('apk-update-notice', undefined, { timeout: CONTROL_TIMEOUT_MS });
  return within(notice).findByRole(role, { name }, { timeout: CONTROL_TIMEOUT_MS });
}

const status = (over: Record<string, unknown> = {}) => ({
  updateAvailable: false,
  indeterminate: false,
  apkUrl: null,
  nativeBuildNumber: 21,
  ...over,
});

const pending = status({
  updateAvailable: true,
  apkUrl: 'https://jarvis.example.com/api/app-updates/app-debug.apk',
  apkVersionCode: 23,
  sizeBytes: 12580819,
});

describe('Settings APK update notice', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.updateNeedsOk.mockResolvedValue(false);
    mocks.playProtectBlockedUpdate.mockResolvedValue(false);
    mocks.getRunningVersion.mockResolvedValue({ version: '1.5.0', gitSha: 'abc1234' });
    mocks.checkApkUpdate.mockResolvedValue(status());
    mocks.getApkInstallPermission.mockResolvedValue({ allowed: true, known: true });
    mocks.hasVerifiedInstallFlow.mockResolvedValue(false);
    mocks.openApkInstallSettings.mockResolvedValue(true);
    mocks.checkForAppUpdates.mockResolvedValue({
      hasUpdate: false,
      isDownloading: false,
      currentGitSha: 'abc1234',
      remoteGitSha: 'abc1234',
      remoteVersion: '1.5.0',
      apkUpdateAvailable: false,
      apkUrl: null,
    });
  });

  // The bug this covers: the notice used to be state written only by "Check Now",
  // so nothing was shown until the user pressed it.
  it('notifies about a pending APK on arrival, without pressing Check Now', async () => {
    mocks.checkApkUpdate.mockResolvedValue(pending);
    renderWithProviders(<Settings />);
    expect(await screen.findByTestId('apk-update-notice')).toBeInTheDocument();
    expect(screen.getByText(/New app version available/i)).toBeInTheDocument();
    expect(screen.getByText(/Install build 23/i)).toBeInTheDocument();
    expect(screen.getByText(/You are on build 21/i)).toBeInTheDocument();
    expect(mocks.checkForAppUpdates).not.toHaveBeenCalled();
  });

  it('offers a browser (Android, Chromebook) the APK file, since it cannot install it itself', async () => {
    mocks.native = false;
    try {
      mocks.checkApkUpdate.mockResolvedValue(pending);
      renderWithProviders(<Settings />);
      const link = await findControlByName(/download link/i, 'link');
      expect(link).toHaveAttribute('href', 'https://jarvis.example.com/api/app-updates/app-debug.apk');
      expect(link).toHaveAttribute('download', 'jarvis-os.apk');
    } finally {
      mocks.native = true;
    }
  });

  it('never hands the app off to a browser', async () => {
    mocks.checkApkUpdate.mockResolvedValue(pending);
    renderWithProviders(<Settings />);
    await screen.findByTestId('apk-update-notice');
    await findControlByName(/install update/i);
    expect(screen.queryByRole('link', { name: /download link/i })).not.toBeInTheDocument();
  });

  it('installs through the native path when the install button is used', async () => {
    mocks.checkApkUpdate.mockResolvedValue(pending);
    renderWithProviders(<Settings />);
    await userEvent.click(await findControlByName(/install update/i));

    await waitFor(() =>
      expect(mocks.downloadAndInstallApk).toHaveBeenCalledWith(
        'https://jarvis.example.com/api/app-updates/app-debug.apk',
      ),
    );
  });

  // Claiming "Up to Date" next to a waiting install was the visible contradiction.
  it('does not claim the app is up to date while an APK is pending', async () => {
    mocks.checkApkUpdate.mockResolvedValue(pending);
    renderWithProviders(<Settings />);
    await screen.findByTestId('apk-update-notice');
    expect(screen.getByText('App Update Ready')).toBeInTheDocument();
    expect(screen.queryByText('Up to Date')).not.toBeInTheDocument();
  });

  it('does not invent a running build number when none is known', async () => {
    mocks.checkApkUpdate.mockResolvedValue({ ...pending, nativeBuildNumber: undefined });
    renderWithProviders(<Settings />);
    const notice = await screen.findByTestId('apk-update-notice');
    expect(notice).toHaveTextContent(/Install build 23/i);
    expect(notice).not.toHaveTextContent(/You are on build/i);
  });

  it('shows no notice when the published build is already installed', async () => {
    mocks.checkApkUpdate.mockResolvedValue(status({ apkUrl: 'https://x/apk', apkVersionCode: 21 }));
    renderWithProviders(<Settings />);
    await screen.findByText('Not Checked');
    expect(screen.queryByTestId('apk-update-notice')).not.toBeInTheDocument();
  });

  it('surfaces an unversionable APK as unknown rather than up to date', async () => {
    mocks.checkApkUpdate.mockResolvedValue(
      status({ indeterminate: true, apkUrl: 'https://x/apk' }),
    );
    renderWithProviders(<Settings />);
    expect(await screen.findByTestId('apk-update-unknown')).toBeInTheDocument();
    expect(screen.queryByTestId('apk-update-notice')).not.toBeInTheDocument();
  });

  it('surfaces a failed probe instead of hiding it', async () => {
    mocks.checkApkUpdate.mockResolvedValue(status({ error: 'Could not reach the update server.' }));
    renderWithProviders(<Settings />);
    expect(await screen.findByTestId('apk-update-error')).toHaveTextContent(
      /Could not check for app updates/i,
    );
  });

  it('re-probes for APK detail when Check Now is pressed', async () => {
    renderWithProviders(<Settings />);
    // Gate on the OTA panel itself, not on "Not Checked" text: the three
    // probes resolve in any order, so the badge text is not a reliable signal
    // that the page has finished settling.
    await waitFor(() => expect(screen.getByRole('button', { name: /check now/i })).toBeEnabled());
    mocks.checkApkUpdate.mockClear();
    await userEvent.click(screen.getByRole('button', { name: /check now/i }));
    await waitFor(() => expect(mocks.checkApkUpdate).toHaveBeenCalled());
  });
});

describe('Settings APK install permission', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.updateNeedsOk.mockResolvedValue(false);
    mocks.playProtectBlockedUpdate.mockResolvedValue(false);
    mocks.getRunningVersion.mockResolvedValue({ version: '1.5.0', gitSha: 'abc1234' });
    mocks.checkApkUpdate.mockResolvedValue(pending);
    mocks.hasVerifiedInstallFlow.mockResolvedValue(false);
    mocks.openApkInstallSettings.mockResolvedValue(true);
    mocks.checkForAppUpdates.mockResolvedValue({
      hasUpdate: false,
      isDownloading: false,
      currentGitSha: 'abc1234',
      remoteGitSha: 'abc1234',
      remoteVersion: '1.5.0',
      apkUpdateAvailable: false,
      apkUrl: null,
    });
  });

  // The permission can only be granted in system Settings, so offering a
  // download first just bounced the user out mid-flow and back again.
  it('offers the one-time grant instead of downloading when not yet permitted', async () => {
    mocks.getApkInstallPermission.mockResolvedValue({ allowed: false, known: true });
    renderWithProviders(<Settings />);

    expect(await findControl('apk-allow-first')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /allow updates/i })).toHaveLength(1);
    expect(screen.queryByRole('button', { name: /install update/i })).not.toBeInTheDocument();
  });

  it('installs directly when the permission is already granted', async () => {
    mocks.getApkInstallPermission.mockResolvedValue({ allowed: true, known: true });
    renderWithProviders(<Settings />);

    await userEvent.click(await findControlByName(/install update/i));

    await waitFor(() =>
      expect(mocks.downloadAndInstallApk).toHaveBeenCalledWith(
        'https://jarvis.example.com/api/app-updates/app-debug.apk',
      ),
    );
  });

  it('opens install settings from the grant button', async () => {
    mocks.getApkInstallPermission.mockResolvedValue({ allowed: false, known: true });
    renderWithProviders(<Settings />);
    await userEvent.click(await screen.findByTestId('background-updates-allow', undefined, { timeout: CONTROL_TIMEOUT_MS }));

    await waitFor(() => expect(mocks.openApkInstallSettings).toHaveBeenCalled());
    expect(mocks.downloadAndInstallApk).not.toHaveBeenCalled();
  });

  // No plugin means no in-app install; offering a button that cannot work is
  // the same trap as the old silent browser fallback.
  it('offers nothing that leaves the app when the install path is unavailable', async () => {
    mocks.getApkInstallPermission.mockResolvedValue({ allowed: false, known: false });
    renderWithProviders(<Settings />);

    await screen.findByTestId('apk-update-notice');
    expect(screen.queryByRole('link', { name: /download link/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /install update/i })).not.toBeInTheDocument();
  });
});

describe('Settings APK verified download flow', () => {
  const verified = status({
    updateAvailable: true,
    apkUrl: 'https://jarvis.example.com/api/app-updates/jarvis-os.apk',
    apkVersionCode: 23,
    apkSha256: SHA,
    sizeBytes: 12580819,
  });

  beforeEach(() => {
    vi.clearAllMocks();
    mocks.updateNeedsOk.mockResolvedValue(false);
    mocks.playProtectBlockedUpdate.mockResolvedValue(false);
    mocks.getRunningVersion.mockResolvedValue({ version: '1.5.0', gitSha: 'abc1234' });
    mocks.checkApkUpdate.mockResolvedValue(verified);
    mocks.getApkInstallPermission.mockResolvedValue({ allowed: true, known: true });
    mocks.hasVerifiedInstallFlow.mockResolvedValue(true);
    mocks.downloadApkWithProgress.mockResolvedValue({ path: '/p', sha256: SHA, bytes: 12580819 });
    mocks.installVerifiedApk.mockResolvedValue(undefined);
    mocks.checkForAppUpdates.mockResolvedValue({
      hasUpdate: false,
      isDownloading: false,
      currentGitSha: 'abc1234',
      remoteGitSha: 'abc1234',
      remoteVersion: '1.5.0',
      apkUpdateAvailable: false,
      apkUrl: null,
    });
  });

  // The whole point: tap Download in the app, never hand off to a browser.
  it('downloads in-app with the published digest rather than opening a link', async () => {
    renderWithProviders(<Settings />);
    await userEvent.click(await findControl('apk-download-button'));

    await waitFor(() =>
      expect(mocks.downloadApkWithProgress).toHaveBeenCalledWith(
        'https://jarvis.example.com/api/app-updates/jarvis-os.apk',
        SHA,
        expect.any(Function),
      ),
    );
    expect(screen.queryByRole('link', { name: /download link/i })).not.toBeInTheDocument();
  });

  it('shows progress while downloading and then offers Install', async () => {
    // The progress state only exists while the download promise is pending, so
    // it has to be held open deliberately or the test can never observe it.
    let settle: (() => void) | null = null;
    mocks.downloadApkWithProgress.mockImplementation((_u, _s, onProgress) => {
      onProgress({ received: 6291456, total: 12580819, percent: 50, done: false });
      return new Promise((resolve) => {
        settle = () => resolve({ path: '/p', sha256: SHA, bytes: 12580819 });
      });
    });

    renderWithProviders(<Settings />);
    await userEvent.click(await findControl('apk-download-button'));

    const bar = await screen.findByTestId('apk-download-bar');
    expect(bar).toHaveStyle({ width: '50%' });
    expect(screen.getByText('50%')).toBeInTheDocument();
    // Still downloading, so no install action yet.
    expect(screen.queryByTestId('apk-install-button')).not.toBeInTheDocument();

    await act(async () => {
      settle!();
    });

    expect(await findControl('apk-install-button')).toBeInTheDocument();
    expect(screen.getByText(/checksum verified/i)).toBeInTheDocument();
  });

  it('installs the verified file through the system installer', async () => {
    renderWithProviders(<Settings />);
    await userEvent.click(await findControl('apk-download-button'));
    await userEvent.click(await findControl('apk-install-button'));
    await waitFor(() => expect(mocks.installVerifiedApk).toHaveBeenCalled());
  });

  // A digest mismatch must never leave the file installable.
  it('surfaces a checksum failure and stays out of the install state', async () => {
    mocks.downloadApkWithProgress.mockRejectedValue(
      new Error('Checksum mismatch: expected ' + SHA + ' but got ' + 'b'.repeat(64)),
    );
    renderWithProviders(<Settings />);
    await userEvent.click(await findControl('apk-download-button'));

    expect(await screen.findByTestId('apk-download-error')).toHaveTextContent(/checksum mismatch/i);
    expect(screen.queryByTestId('apk-install-button')).not.toBeInTheDocument();
    // And it can be retried.
    expect(await findControl('apk-download-button')).toBeInTheDocument();
  });

  // The web bundle can be newer than the installed APK, so the verified flow
  // must be feature-detected rather than assumed.
  it('falls back to the in-app install, not a link, when this build cannot verify downloads', async () => {
    mocks.hasVerifiedInstallFlow.mockResolvedValue(false);
    renderWithProviders(<Settings />);
    expect(await findControlByName(/install update/i)).toBeInTheDocument();
    expect(screen.queryByTestId('apk-download-button')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /download link/i })).not.toBeInTheDocument();
  });

  it('does not offer a verified install when the server published no digest', async () => {
    mocks.checkApkUpdate.mockResolvedValue({ ...verified, apkSha256: undefined });
    renderWithProviders(<Settings />);
    await screen.findByTestId('apk-update-notice');
    expect(await screen.findByRole('button', { name: /install update/i }, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.queryByTestId('apk-download-button')).not.toBeInTheDocument();
  });

  it('downloads first and asks for the one-time grant only at Install', async () => {
    mocks.getApkInstallPermission.mockResolvedValue({ allowed: false, known: true });
    renderWithProviders(<Settings />);
    await userEvent.click(await findControl('apk-download-button'));
    // The only Allow updates button is the Background updates row's.
    expect(await findControl('apk-allow-first')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /allow updates/i })).toHaveLength(1);
    expect(screen.queryByTestId('apk-install-button')).not.toBeInTheDocument();
  });

  // The regression this covers: the notice ended in `: null`, so a build
  // without the ApkInstall plugin showed an amber "App Update Ready" banner
  // with no button at all -- indistinguishable from a broken app. The
  // unverified fallback above never fired there either, because it required
  // perm.known, which is exactly what an absent plugin cannot report.
  describe('a build that cannot install updates in-app', () => {
    beforeEach(() => {
      // An APK built before ApkInstallPlugin existed: neither probe can find
      // the plugin, so both answers are negative.
      mocks.hasVerifiedInstallFlow.mockResolvedValue(false);
      mocks.getApkInstallPermission.mockResolvedValue({ allowed: false, known: false });
    });

    it('says so and gives the one step that fixes it, rather than showing no button', async () => {
      renderWithProviders(<Settings />);
      const notice = await findControl('apk-install-unavailable');
      expect(notice).toHaveTextContent(/cannot install updates from inside itself/i);
      expect(notice).toHaveTextContent(/after that, updates download and install on their own/i);
    });

    it('still offers the APK file, because that is the only way out', async () => {
      renderWithProviders(<Settings />);
      const link = await findControlByName(/this link/i, 'link');
      expect(link).toHaveAttribute('href', verified.apkUrl);
    });

    it('does not offer a browser handoff as if it were the answer', async () => {
      renderWithProviders(<Settings />);
      await findControl('apk-install-unavailable');
      expect(screen.queryByRole('link', { name: /download link/i })).not.toBeInTheDocument();
    });
  });

  it('says when it cannot verify the download, beside the button it still offers', async () => {
    mocks.checkApkUpdate.mockResolvedValue({ ...verified, apkSha256: undefined });
    renderWithProviders(<Settings />);
    expect(await findControlByName(/install update/i)).toBeInTheDocument();
    expect(await findControl('apk-install-nodigest')).toHaveTextContent(/no checksum/i);
  });
});

describe('background updates row', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.native = true;
    mocks.updateNeedsOk.mockResolvedValue(false);
    mocks.playProtectBlockedUpdate.mockResolvedValue(false);
    mocks.getRunningVersion.mockResolvedValue({ version: '1.5.0', gitSha: 'abc1234' });
    mocks.checkApkUpdate.mockResolvedValue(status());
    mocks.hasVerifiedInstallFlow.mockResolvedValue(false);
    mocks.openApkInstallSettings.mockResolvedValue(true);
  });

  it('shows the permission is on even when no update is waiting', async () => {
    mocks.getApkInstallPermission.mockResolvedValue({ allowed: true, known: true });
    renderWithProviders(<Settings />);
    expect(await screen.findByTestId('background-updates-on', undefined, { timeout: CONTROL_TIMEOUT_MS })).toHaveTextContent('Allowed');
    expect(screen.queryByTestId('apk-update-notice')).toBeNull();
  });

  it('offers Allow updates whenever the permission is off', async () => {
    mocks.getApkInstallPermission.mockResolvedValue({ allowed: false, known: true });
    renderWithProviders(<Settings />);
    const allow = await screen.findByTestId('background-updates-allow', undefined, { timeout: CONTROL_TIMEOUT_MS });
    await userEvent.click(allow);
    expect(mocks.openApkInstallSettings).toHaveBeenCalled();
  });

  it('says when a background update waited for an OK instead of popping up', async () => {
    mocks.getApkInstallPermission.mockResolvedValue({ allowed: true, known: true });
    mocks.updateNeedsOk.mockResolvedValue(true);
    mocks.checkApkUpdate.mockResolvedValue(status({ updateAvailable: true, apkUrl: '/api/app-updates/jarvis-os.apk', apkVersionCode: 99 }));
    renderWithProviders(<Settings />);
    expect(await screen.findByTestId('apk-needs-ok', undefined, { timeout: CONTROL_TIMEOUT_MS })).toBeInTheDocument();
  });
});

describe('Play Protect', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.native = true;
    mocks.updateNeedsOk.mockResolvedValue(false);
    mocks.getRunningVersion.mockResolvedValue({ version: '1.5.0', gitSha: 'abc1234' });
    mocks.checkApkUpdate.mockResolvedValue(status());
    mocks.getApkInstallPermission.mockResolvedValue({ allowed: true, known: true });
    mocks.hasVerifiedInstallFlow.mockResolvedValue(false);
    mocks.openPlayProtectSettings.mockResolvedValue(true);
  });

  it('says when Play Protect stopped an update and opens its settings', async () => {
    mocks.playProtectBlockedUpdate.mockResolvedValue(true);
    renderWithProviders(<Settings />);
    await userEvent.click(await screen.findByTestId('play-protect-open', undefined, { timeout: CONTROL_TIMEOUT_MS }));
    expect(mocks.openPlayProtectSettings).toHaveBeenCalled();
    expect(screen.queryByTestId('play-protect-row')).toBeNull();
  });

  it('shows nothing about Play Protect when no update was stopped', async () => {
    mocks.playProtectBlockedUpdate.mockResolvedValue(false);
    renderWithProviders(<Settings />);
    await screen.findByTestId('background-updates-on', undefined, { timeout: CONTROL_TIMEOUT_MS });
    expect(screen.queryByTestId('play-protect-row')).toBeNull();
  });
});
