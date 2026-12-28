import { Capacitor, registerPlugin } from '@capacitor/core';
import { CapacitorUpdater } from '@capgo/capacitor-updater';
import { App } from '@capacitor/app';
import { getServerOrigin } from './serverUrl';
import { DEFAULT_SERVER_URL } from './serverDefaults';
import { preserveDeepLinkForReload } from './pendingDeepLink';
import axios from 'axios';
import toast from 'react-hot-toast';

export interface AppVersionInfo {
  version: string;
  git_sha: string;
  build_timestamp?: string;
  release_notes?: string;
  bundle_url?: string;
  bundle_available?: boolean;
  apk_available?: boolean;
  apk_url?: string | null;
  apk_size_bytes?: number;
  apk_version_code?: number;
  apk_version_name?: string | null;
  /** SHA-256 of the served APK, so the client can verify what it downloads. */
  apk_sha256?: string | null;
  /** Which packaged app flavor this metadata describes (full/beloved/family/bible/kiosk). */
  apk_flavor?: string;
}

let cachedAppFlavor: string | null = null;
export async function getAppFlavor(): Promise<string> {
  if (cachedAppFlavor) return cachedAppFlavor;
  if (!Capacitor.isNativePlatform()) {
    cachedAppFlavor = 'full';
    return cachedAppFlavor;
  }
  try {
    const mod = await import('../plugins/deviceInfo');
    const info = await mod.default.getAppInfo();
    const f = (info?.appFlavor || '').trim().toLowerCase();
    cachedAppFlavor = f || 'full';
  } catch {
    cachedAppFlavor = 'full';
  }
  return cachedAppFlavor;
}

export interface CheckUpdateResult {
  hasUpdate: boolean;
  isDownloading: boolean;
  currentGitSha: string;
  remoteGitSha: string;
  remoteVersion: string;
  releaseNotes?: string;
  apkUpdateAvailable: boolean;
  apkUrl?: string | null;
  /** Set when an update was found but deliberately not applied (see reason). */
  blockedReason?: string;
}

export interface ApkUpdateStatus {
  /** Server advertises a build strictly newer than the one running. */
  updateAvailable: boolean;
  /**
   * Server has an APK but not enough metadata to compare versions. We refuse
   * to call this "up to date"; the honest answer is that we do not know.
   */
  indeterminate: boolean;
  apkUrl: string | null;
  apkVersionCode?: number;
  /**
   * SHA-256 the server computed over the APK it is serving. Required before we
   * will download-and-install; a missing digest means we cannot authenticate
   * what we fetched, so we fall back to the browser link rather than install
   * an unverified binary.
   */
  apkSha256?: string;
  /**
   * versionCode of the running native build, or `undefined` when it is not
   * knowable: a browser is not running an APK at all, so there is no honest
   * number to quote. Never substitute a placeholder for display.
   */
  nativeBuildNumber?: number;
  sizeBytes?: number;
  /** Populated when the probe itself failed; never silently treated as "current". */
  error?: string;
}

/**
 * Version code of the running native build, or undefined when unknown.
 * Returning a made-up number here would be quoted to the user as fact.
 */
async function getNativeBuildNumber(): Promise<number | undefined> {
  if (!Capacitor.isNativePlatform()) return undefined;
  try {
    const appInfo = await App.getInfo();
    return parseInt(appInfo.build, 10) || undefined;
  } catch {
    return undefined;
  }
}

/** The not-configured error from getServerOrigin, so it is shown instead of a vague one. */
function noServerMessage(err: unknown): string | undefined {
  return err instanceof Error && err.message.startsWith('No Jarvis server is configured') ? err.message : undefined;
}

/** Hosts known to serve https: the server in use and the build's default gateway. */
function httpsHosts(origin: string): Set<string> {
  const hosts = new Set<string>();
  for (const candidate of [origin, DEFAULT_SERVER_URL]) {
    try {
      const parsed = new URL(candidate);
      if (parsed.protocol === 'https:') hosts.add(parsed.hostname);
    } catch {
      // Empty or unparseable: contributes no host.
    }
  }
  return hosts;
}

/** Upgrade an http URL to https when its host is one the app reaches over https. */
function upgradeToOriginScheme(origin: string, url: string): string {
  try {
    const target = new URL(url);
    if (target.protocol === 'http:' && httpsHosts(origin).has(target.hostname)) {
      target.protocol = 'https:';
      if (target.port === '80') target.port = '';
      return target.toString();
    }
  } catch {
    // Not a parseable URL: hand it back untouched.
  }
  return url;
}

/**
 * Turn a server-relative update path into an absolute URL.
 * The published metadata can carry the server's own host over plain http
 * (a legacy value); when the app reaches that host over https, upgrade it.
 * Any other host is left exactly as published.
 */
function resolveUpdateUrl(origin: string, url: string): string {
  if (url.startsWith('http')) {
    return upgradeToOriginScheme(origin, url);
  }
  return `${origin}${url.startsWith('/') ? '' : '/'}${url}`;
}

/** Decide whether the published APK is newer than the running native build. */
function evaluateApk(remote: AppVersionInfo, nativeBuildNumber: number | undefined, apkUrl: string | null) {
  if (!remote.apk_available || !apkUrl) {
    return { updateAvailable: false, indeterminate: false };
  }
  if (typeof remote.apk_version_code !== 'number') {
    // An APK exists but we cannot compare it. Reporting "up to date" here
    // would be a guess, so report the uncertainty instead.
    return { updateAvailable: false, indeterminate: true };
  }
  if (nativeBuildNumber !== undefined) {
    return { updateAvailable: remote.apk_version_code > nativeBuildNumber, indeterminate: false };
  }
  if (nativeBuildNumber === undefined && Capacitor.isNativePlatform()) {
    // A device whose build we failed to read: claiming either way is a guess,
    // and guessing "up to date" would hide a real update. Say we cannot tell.
    return { updateAvailable: false, indeterminate: true };
  }
  // A browser is not running an APK at all, so there is no installed build to
  // compare against. A published build is still worth offering where it can
  // be installed (an Android browser, or a Chromebook, which runs Android
  // apps); a desktop browser cannot install it, so it is not offered there.
  // The notice omits any "you are on build N" claim, since nativeBuildNumber
  // is undefined.
  return { updateAvailable: browserCanInstallApk(), indeterminate: false };
}

/** Whether this browser's device can install an Android APK: Android itself,
 *  or ChromeOS (Chromebooks run Android apps). */
export function browserCanInstallApk(userAgent: string = typeof navigator === 'undefined' ? '' : navigator.userAgent): boolean {
  return /Android|CrOS/i.test(userAgent);
}

let isInitialized = false;
let currentRuntimeSha: string = typeof __BUILD_SHA__ === 'string' ? __BUILD_SHA__ : 'unknown';

// Native build last known to CapGo. Bumping versionCode (new APK) must drop any
// OTA web bundle that predates it, otherwise CapGo keeps serving stale JS over
// the freshly installed APK assets (sensor UI, plugins, widget auth, etc.).
const LAST_NATIVE_BUILD_KEY = 'jarvis_last_native_build';

// --- OTA loop guard --------------------------------------------------------
// `CapacitorUpdater.set()` destroys the JS context and reloads the app
// immediately; it does not merely stage a bundle for later. So an update check
// that always reports "newer" becomes an endless download -> reload cycle. That
// is exactly what happens when the SHA the server advertises is not the SHA
// baked into the bundle it actually serves.
//
// We record the version we are about to install; on the next boot we check
// whether we are really running it. If not, the server's metadata does not
// describe its own bundle, so we blacklist that version instead of chasing it
// forever.
const PENDING_SHA_KEY = 'jarvis_ota_pending_sha';
const REJECTED_SHAS_KEY = 'jarvis_ota_rejected_shas';
const MAX_REJECTED_TRACKED = 10;

function shaMatches(a: string, b: string): boolean {
  if (!a || !b || a === 'unknown' || b === 'unknown') return false;
  return a.startsWith(b) || b.startsWith(a);
}

function readLocal(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeLocal(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    // storage unavailable: the guard degrades to a no-op rather than throwing
  }
}

function getRejectedShas(): string[] {
  const raw = readLocal(REJECTED_SHAS_KEY);
  if (!raw) return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === 'string') : [];
  } catch {
    return [];
  }
}

function rejectSha(sha: string): void {
  if (!sha || sha === 'unknown') return;
  const list = getRejectedShas().filter((s) => s !== sha);
  list.push(sha);
  writeLocal(REJECTED_SHAS_KEY, JSON.stringify(list.slice(-MAX_REJECTED_TRACKED)));
}

function isRejected(sha: string): boolean {
  return getRejectedShas().some((s) => shaMatches(s, sha));
}

/**
 * Compare the bundle we last tried to install against what is actually running.
 * A mismatch means the server advertised a version its bundle does not contain,
 * so we blacklist it and stop reload-looping on it.
 */
function reconcilePendingUpdate(): void {
  const pending = readLocal(PENDING_SHA_KEY);
  if (!pending) return;
  writeLocal(PENDING_SHA_KEY, null);

  if (shaMatches(currentRuntimeSha, pending)) {
    console.log(`[AppUpdater] OTA bundle ${pending} applied successfully.`);
    return;
  }

  rejectSha(pending);
  console.warn(
    `[AppUpdater] Server advertised OTA version "${pending}" but the bundle it served ` +
    `reports "${currentRuntimeSha}". Ignoring that version to avoid a reload loop. ` +
    `Fix on the server: republish so /api/app-updates/version matches bundle.zip's version.json.`,
  );
}

/** Forget blacklisted versions so a manual check can retry from scratch. */
export function resetUpdateGuard(): void {
  writeLocal(REJECTED_SHAS_KEY, null);
  writeLocal(PENDING_SHA_KEY, null);
}

/**
 * Get current runtime web SHA from version.json bundled with the web app.
 * Falls back to the __BUILD_SHA__ constant embedded at build time, so native
 * builds always know their own SHA even if /version.json is unavailable.
 */
export async function getRunningVersion(): Promise<{ version: string; gitSha: string }> {
  try {
    const res = await fetch('/version.json?t=' + Date.now(), { cache: 'no-cache' });
    if (res.ok) {
      const data = await res.json();
      currentRuntimeSha = data.gitSha || data.git_sha || currentRuntimeSha;
      return { version: data.version || '', gitSha: currentRuntimeSha };
    }
  } catch {
    // ignore and fall back to embedded build SHA
  }
  // No version.json: say nothing rather than a made-up version number.
  return { version: '', gitSha: currentRuntimeSha };
}

/**
 * Call on app startup to notify CapGo plugin the bundle loaded successfully,
 * preventing accidental rollback, and triggers a background check for updates.
 */
export async function initAppUpdater(): Promise<void> {
  if (isInitialized) return;
  isInitialized = true;

  await getRunningVersion();

  // Detect a new APK install/upgrade BEFORE reconciling: a new native build
  // ships its own web layer, so an OTA bundle staged under the previous build
  // (and any version blacklisted because it could not match that old layer) is
  // stale - the SHA we staged then can never equal the SHA this build runs.
  // Clearing it here stops every APK upgrade from blacklisting a perfectly
  // good server version and blocking the next update.
  let nativeBuildNumber = 1;
  let lastBuild = 0;
  let needsNativeReset = false;
  if (Capacitor.isNativePlatform()) {
    try {
      const appInfo = await App.getInfo();
      nativeBuildNumber = parseInt(appInfo.build, 10) || 1;
    } catch {
      // keep default
    }

    // New APK install/upgrade: discard any OTA bundle from a previous native
    // build so the APK's bundled assets are what the WebView loads.
    // MUST record the build (and notify ready) BEFORE reset(): reset destroys
    // this JS context and reloads the app; nothing after it runs.
    lastBuild = parseInt(readLocal(LAST_NATIVE_BUILD_KEY) || '0', 10) || 0;
    needsNativeReset = nativeBuildNumber > lastBuild;
    if (needsNativeReset || !readLocal(LAST_NATIVE_BUILD_KEY)) {
      writeLocal(LAST_NATIVE_BUILD_KEY, String(nativeBuildNumber));
    }
    if (needsNativeReset) {
      resetUpdateGuard();
    }
  }

  reconcilePendingUpdate();

  if (Capacitor.isNativePlatform()) {
    try {
      await CapacitorUpdater.notifyAppReady();
      console.log('[AppUpdater] CapGo updater notified: app ready, bundle verified');
    } catch (err) {
      console.warn('[AppUpdater] Failed to notify app ready:', err);
    }

    if (needsNativeReset) {
      try {
        console.log(
          `[AppUpdater] Native build ${nativeBuildNumber} > ${lastBuild}; reset CapGo to bundled assets`,
        );
        // The reload must not drop a deep link the person tapped on their way.
        preserveDeepLinkForReload();
        await CapacitorUpdater.reset({ toLastSuccessful: false });
      } catch (err) {
        console.warn('[AppUpdater] CapGo reset after native upgrade failed:', err);
      }
    }

    // Schedule background check 3 seconds after launch to keep startup lightning fast
    setTimeout(() => {
      void checkForAppUpdates({ silent: true });
      void autoUpdateApk();
    }, 3000);

    // Periodic silent re-check (every 6 hours) for long-lived sessions
    setInterval(() => {
      void checkForAppUpdates({ silent: true });
      void autoUpdateApk();
    }, 6 * 60 * 60 * 1000);

    // A downloaded APK is installed once the app goes to the background, so
    // nobody is thrown out of what they were doing.
    try {
      void App.addListener('pause', () => {
        void installStagedApk();
        void applyStagedBundle();
      }).catch(() => {});
      // A phone keeps Jarvis alive in the background for days, so launch alone
      // is not enough: look for a new web bundle every time it comes back.
      void App.addListener('resume', () => {
        void checkForAppUpdates({ silent: true });
        void autoUpdateApk();
      }).catch(() => {});
    } catch {
      // No app lifecycle events: the next launch's check installs it instead.
    }
  }
}

/**
 * Check for updates against current server endpoint (local LAN or external domain).
 *
 * Silent (background) checks stage the bundle with `next()`, which activates on
 * the next cold start. Only an explicit user-initiated check applies it with
 * `set()`, which reloads the app there and then.
 */
export async function checkForAppUpdates(options: { silent?: boolean } = {}): Promise<CheckUpdateResult> {
  try {
    // Inside the try: with no server configured this throws a descriptive error.
    const origin = getServerOrigin();
    const flavor = await getAppFlavor();
    const updateUrl = `${origin}/api/app-updates/version?flavor=${encodeURIComponent(flavor)}`;
    const resp = await axios.get<AppVersionInfo>(updateUrl, { timeout: 7000 });
    const remote = resp.data;

    await getRunningVersion();

    const nativeBuildNumber = await getNativeBuildNumber();
    const apkUrl = remote.apk_url ? resolveUpdateUrl(origin, remote.apk_url) : null;
    const { updateAvailable: apkUpdateAvailable } = evaluateApk(remote, nativeBuildNumber, apkUrl);

    const hasWebUpdate = Boolean(
      remote.bundle_available &&
      remote.git_sha &&
      remote.git_sha !== 'unknown' &&
      currentRuntimeSha !== 'unknown' &&
      !shaMatches(currentRuntimeSha, remote.git_sha)
    );

    const effectiveBundleUrl = remote.bundle_url ? resolveUpdateUrl(origin, remote.bundle_url) : '';

    const baseResult: CheckUpdateResult = {
      hasUpdate: hasWebUpdate,
      isDownloading: false,
      currentGitSha: currentRuntimeSha,
      remoteGitSha: remote.git_sha,
      remoteVersion: remote.version,
      releaseNotes: remote.release_notes,
      apkUpdateAvailable,
      apkUrl,
    };

    if (hasWebUpdate && effectiveBundleUrl && Capacitor.isNativePlatform()) {
      // A version we already installed once without the runtime SHA changing is
      // mislabelled on the server. Applying it again would just reload forever.
      if (isRejected(remote.git_sha)) {
        const reason =
          `Server version "${remote.git_sha}" does not match the bundle it serves ` +
          `(still running "${currentRuntimeSha}" after installing it). Update skipped.`;
        console.warn(`[AppUpdater] ${reason}`);
        if (!options.silent) {
          toast.error('Update on the server is mislabelled. Skipping to avoid a restart loop.', {
            id: 'app-update',
            duration: 8000,
          });
        }
        return { ...baseResult, blockedReason: reason };
      }

      if (!options.silent) {
        toast.loading('Downloading update...', { id: 'app-update' });
      }

      console.log(`[AppUpdater] Downloading OTA bundle from ${effectiveBundleUrl} (version: ${remote.git_sha})`);
      const bundle = await CapacitorUpdater.download({
        url: effectiveBundleUrl,
        version: remote.git_sha,
      });

      // Record the attempt BEFORE activating: set()/next() may tear down this
      // JS context, and the next boot needs to know what we expected to get.
      writeLocal(PENDING_SHA_KEY, remote.git_sha);

      if (options.silent) {
        // Background check: stage only. `next()` activates on the next cold
        // start instead of yanking the app out from under the user.
        await CapacitorUpdater.next({ id: bundle.id });
        stagedBundleId = bundle.id;
        console.log('[AppUpdater] Update staged; applies when the app goes to the background.');
        return { ...baseResult, hasUpdate: true };
      }

      toast.success('Update ready! Restarting...', { id: 'app-update' });
      // NOTE: set() destroys the JS context and reloads immediately; nothing
      // after this line is guaranteed to run.
      preserveDeepLinkForReload();
      await CapacitorUpdater.set({ id: bundle.id });
      return { ...baseResult, hasUpdate: true };
    }

    if (!options.silent) {
      if (apkUpdateAvailable) {
        toast('New native APK build available.', { icon: '📦' });
      } else {
        toast.success('Jarvis OS is up to date!', { id: 'app-update' });
      }
    }

    return baseResult;
  } catch (err) {
    if (!options.silent) {
      console.error('[AppUpdater] Failed to check for updates:', err);
      toast.error(noServerMessage(err) ?? 'Unable to reach update server.', { id: 'app-update' });
    }
    // A failed download must not leave a pending marker behind, or the next
    // boot would wrongly blacklist a version we never actually installed.
    writeLocal(PENDING_SHA_KEY, null);
    return {
      hasUpdate: false,
      isDownloading: false,
      currentGitSha: currentRuntimeSha,
      remoteGitSha: 'unknown',
      remoteVersion: '',
      apkUpdateAvailable: false,
    };
  }
}

interface ApkInstallPlugin {
  canInstall(): Promise<{ allowed: boolean }>;
  openInstallSettings(): Promise<void>;
  installApk(opts: { url: string }): Promise<{ message: string }>;
  /** Present only on builds that verify the download; see hasVerifiedFlow(). */
  downloadApk?(opts: { url: string; sha256: string }): Promise<{ path: string; sha256: string; bytes: number }>;
  installDownloadedApk?(): Promise<{ message: string }>;
  backgroundUpdates?(): Promise<{ native: boolean }>;
  selfUpdateSupported?(): Promise<{ supported: boolean }>;
  /** A background update Android would only install with the person's OK (builds after 682). */
  updateNeedsOk?(): Promise<{ needsOk: boolean; versionCode: number; playProtect?: boolean }>;
  openPlayProtectSettings?(): Promise<{ opened: boolean }>;
  isApkDownloaded?(): Promise<{ downloaded: boolean }>;
  clearDownloadedApk?(): Promise<void>;
  addListener?(event: 'downloadProgress', cb: (p: ApkDownloadProgress) => void): Promise<{ remove(): Promise<void> }>;
}

export interface ApkDownloadProgress {
  received: number;
  total: number;
  percent: number;
  done: boolean;
}

export interface ApkDownloadResult {
  path: string;
  sha256: string;
  bytes: number;
}

let apkInstallPlugin: ApkInstallPlugin | null | undefined;

/**
 * The native installer plugin, or null where it is not registered.
 *
 * Synchronous on purpose, and never awaited: a Capacitor plugin is a Proxy
 * that answers *every* property with a method wrapper, `then` included, so
 * returning it from an async function (or awaiting it) makes JavaScript treat
 * it as a promise and wait on `plugin.then(...)` -- a native call that never
 * settles. That is how every install step used to hang: no permission, no
 * download button, and before that only the browser link was ever offered.
 */
function getApkInstallPlugin(): ApkInstallPlugin | null {
  if (!Capacitor.isNativePlatform()) return null;
  if (apkInstallPlugin !== undefined) return apkInstallPlugin;
  try {
    apkInstallPlugin = registerPlugin<ApkInstallPlugin>('ApkInstall');
  } catch (err) {
    console.warn('[AppUpdater] Could not reach the ApkInstall plugin:', err);
    apkInstallPlugin = null;
  }
  return apkInstallPlugin;
}

/** The methods the installed APK's ApkInstall plugin really has, from the
 *  plugin headers the native side registers (the Proxy cannot tell: it
 *  claims every name). Null when the headers cannot be read. */
function nativeApkInstallMethods(): Set<string> | null {
  const headers = (globalThis as { Capacitor?: { PluginHeaders?: Array<{ name: string; methods?: Array<{ name: string }> }> } })
    .Capacitor?.PluginHeaders;
  if (!Array.isArray(headers)) return null;
  const header = headers.find((h) => h.name === 'ApkInstall');
  return new Set((header?.methods ?? []).map((m) => m.name));
}

/** Test seam: forget the cached plugin. */
export function __resetApkInstallPlugin(): void {
  apkInstallPlugin = undefined;
}

export interface ApkInstallPermission {
  /** The OS will let this app install an APK. */
  allowed: boolean;
  /**
   * False when we could not find out (a browser, or a build without the
   * plugin). Distinct from `allowed: false`, which is a real "not yet granted".
   */
  known: boolean;
}

/**
 * Whether this device can install an APK yet.
 *
 * Android requires a one-time per-app "Install unknown apps" grant, and it can
 * only be given in system Settings -- there is no way to ask for it inline. So
 * the grant is surfaced *before* the user commits to installing, turning a
 * confusing mid-flow jump into Settings into a single deliberate step.
 */
/**
 * Whether a background update stopped because Android wants the person's OK.
 * Jarvis never puts that on screen by itself: Settings, App update says so and
 * the Install button there finishes it. False on builds that cannot tell.
 */
export async function updateNeedsOk(): Promise<boolean> {
  const ApkInstall = getApkInstallPlugin();
  if (!ApkInstall || typeof ApkInstall.updateNeedsOk !== 'function') return false;
  try {
    return (await ApkInstall.updateNeedsOk()).needsOk === true;
  } catch (err) {
    console.warn('[AppUpdater] update-needs-OK probe failed:', err);
    return false;
  }
}

/** Whether Google Play Protect refused the last update (its scan prompt). False when unknown. */
export async function playProtectBlockedUpdate(): Promise<boolean> {
  const ApkInstall = getApkInstallPlugin();
  if (!ApkInstall || typeof ApkInstall.updateNeedsOk !== 'function') return false;
  try {
    return (await ApkInstall.updateNeedsOk()).playProtect === true;
  } catch {
    return false;
  }
}

/** Open Play Protect's settings; the refused update is tried again afterwards in the background. */
export async function openPlayProtectSettings(): Promise<boolean> {
  const ApkInstall = getApkInstallPlugin();
  if (!ApkInstall || typeof ApkInstall.openPlayProtectSettings !== 'function') return false;
  return (await ApkInstall.openPlayProtectSettings()).opened;
}

export async function getApkInstallPermission(): Promise<ApkInstallPermission> {
  const ApkInstall = getApkInstallPlugin();
  if (!ApkInstall) return { allowed: false, known: false };
  try {
    const can = await ApkInstall.canInstall();
    return { allowed: Boolean(can.allowed), known: true };
  } catch (err) {
    console.warn('[AppUpdater] Install-permission probe failed:', err);
    return { allowed: false, known: false };
  }
}

/**
 * Whether this build can download-and-verify an update itself.
 *
 * The web bundle arrives over OTA, so a brand new UI can land on a device
 * still running the previous APK. Rather than fail, the UI falls back to the
 * old download-and-install path, which does not verify -- so the digest check
 * is honest about when it is actually happening.
 */
export async function hasVerifiedInstallFlow(): Promise<boolean> {
  if (!getApkInstallPlugin()) return false;
  const methods = nativeApkInstallMethods();
  // Without headers to read, assume the verified flow: every APK since build
  // 24 has it, and an older one reports the missing method as an error.
  return methods ? methods.has('downloadApk') && methods.has('installDownloadedApk') : true;
}

/**
 * Download the update, reporting progress, and verify it against the digest
 * the server published. Rejects on a checksum mismatch or a short read, and
 * the file is never left installable in either case.
 */
export async function downloadApkWithProgress(
  apkUrl: string,
  sha256: string,
  onProgress: (p: ApkDownloadProgress) => void,
): Promise<ApkDownloadResult> {
  const ApkInstall = getApkInstallPlugin();
  if (!ApkInstall || typeof ApkInstall.downloadApk !== 'function') {
    throw new Error('This build cannot download updates in-app.');
  }
  const handle = ApkInstall.addListener?.('downloadProgress', onProgress);
  try {
    return await ApkInstall.downloadApk({ url: apkUrl, sha256 });
  } finally {
    await (await handle)?.remove();
  }
}

/** Hand the verified, downloaded APK to the system installer. */
export async function installVerifiedApk(): Promise<void> {
  const ApkInstall = getApkInstallPlugin();
  if (!ApkInstall || typeof ApkInstall.installDownloadedApk !== 'function') {
    throw new Error('This build cannot install a downloaded update.');
  }
  await ApkInstall.installDownloadedApk();
}

/** Open the OS screen where "Install unknown apps" is granted. */
export async function openApkInstallSettings(): Promise<boolean> {
  const ApkInstall = getApkInstallPlugin();
  if (!ApkInstall) return false;
  try {
    await ApkInstall.openInstallSettings();
    return true;
  } catch (err) {
    console.warn('[AppUpdater] Could not open install settings:', err);
    return false;
  }
}

/**
 * Download and launch Android system package installer for APK updates.
 * Uses the native ApkInstall plugin (self-signed, no Play Store). There is no
 * browser fallback: see the note in the body for why.
 */
export async function downloadAndInstallApk(apkUrl: string): Promise<void> {
  if (!apkUrl) return;

  // Off-device there is no package installer to hand off to. The old
  // `window.open(url, '_system')` fallback dumped the user into a browser to
  // fetch a file, which is several steps worse than saying so plainly -- and
  // it silently masked a broken in-app installer as "working".
  if (!Capacitor.isNativePlatform()) {
    toast('Installing the app update needs the Jarvis OS Android app.', {
      id: 'apk-install',
      duration: 6000,
    });
    return;
  }

  const ApkInstall = getApkInstallPlugin();
  if (!ApkInstall) {
    console.warn('[AppUpdater] ApkInstall plugin is not available on this build.');
    toast('This build cannot install updates in-app. Use the download link instead.', {
      id: 'apk-install',
      duration: 8000,
    });
    return;
  }

  try {
    const can = await ApkInstall.canInstall();
    if (!can.allowed) {
      toast('Turn on "Install unknown apps" for Jarvis OS, then tap Install again.', {
        id: 'apk-install',
        duration: 9000,
      });
      await ApkInstall.openInstallSettings();
      return;
    }
    toast.loading('Downloading update...', { id: 'apk-install', duration: 60000 });
    await ApkInstall.installApk({ url: apkUrl });
    toast.success('Installer opened. Tap Install.', { id: 'apk-install', duration: 5000 });
  } catch (err) {
    // No browser fallback on purpose: a silent hand-off to a browser is what
    // made this look broken. Say what happened and leave the link visible.
    console.error('[AppUpdater] In-app APK install failed:', err);
    toast.error('Could not start the installer. Use the download link instead.', {
      id: 'apk-install',
      duration: 8000,
    });
  }
}

/**
 * Ask only "is a newer native APK published?" and nothing else.
 *
 * Deliberately does NOT call `checkForAppUpdates`: on a device that stages an
 * OTA bundle (`next()`) and raises a toast, which would be a nasty surprise
 * just for opening Settings. This probe has no side effects, so the update
 * section can show an accurate notice on arrival instead of only after the
 * user presses "Check Now".
 */
export async function checkApkUpdate(): Promise<ApkUpdateStatus> {
  const nativeBuildNumber = await getNativeBuildNumber();

  try {
    // Inside the try: with no server configured this throws a descriptive error.
    const origin = getServerOrigin();
    const resp = await axios.get<AppVersionInfo>(`${origin}/api/app-updates/version`, { timeout: 7000 });
    const remote = resp.data;
    const apkUrl = remote.apk_url ? resolveUpdateUrl(origin, remote.apk_url) : null;
    const { updateAvailable, indeterminate } = evaluateApk(remote, nativeBuildNumber, apkUrl);

    return {
      updateAvailable,
      indeterminate,
      apkUrl,
      apkVersionCode: remote.apk_version_code,
      apkSha256: remote.apk_sha256 ?? undefined,
      nativeBuildNumber,
      sizeBytes: remote.apk_size_bytes,
    };
  } catch (err) {
    console.error('[AppUpdater] APK update probe failed:', err);
    return {
      updateAvailable: false,
      indeterminate: false,
      apkUrl: null,
      nativeBuildNumber,
      error: noServerMessage(err) ?? 'Could not reach the update server.',
    };
  }
}

/* ------------------------------------------------------------------ */
/* Automatic APK updates                                               */
/* ------------------------------------------------------------------ */

const AUTO_APK_TRIED_KEY = 'jarvis_auto_apk_tried';
const AUTO_APK_RETRY_MS = 6 * 60 * 60 * 1000;

let stagedApkVersion: number | null = null;
/** A web bundle downloaded in the background, applied once the app is out of sight. */
let stagedBundleId: string | null = null;

/**
 * Switch to a staged web bundle while nobody is looking. Waiting for the next
 * cold start left phones that keep Jarvis in the background on old code for
 * days. Not during a live call: the reload would end it.
 */
async function applyStagedBundle(): Promise<void> {
  if (!stagedBundleId || updateBusy()) return;
  const id = stagedBundleId;
  stagedBundleId = null;
  try {
    preserveDeepLinkForReload();
    await CapacitorUpdater.set({ id });
  } catch (err) {
    stagedBundleId = id;
    console.warn('[AppUpdater] Applying the staged bundle failed:', err);
  }
}
let autoApkRunning = false;
let updateBusy: () => boolean = () => false;

/**
 * Something that must not be cut off by the app restarting into a new APK
 * (a live call). The install waits for the next time it is not busy.
 */
export function setApkUpdateBusyCheck(check: () => boolean): void {
  updateBusy = check;
}

/**
 * Download a newer APK on its own when the server publishes one, verified
 * against the published digest, and install it the next time the app goes
 * to the background. Android 12+ installs it without a tap once Jarvis has
 * installed itself before (native SelfUpdate), and Jarvis Guard lets its own
 * update screen through, so a child's phone no longer needs a parent's
 * unlock for every update. Each version is tried at most every six hours.
 */
export async function autoUpdateApk(now: number = Date.now()): Promise<void> {
  if (autoApkRunning || Capacitor.getPlatform() !== 'android') return;
  autoApkRunning = true;
  try {
    if (await nativeUpdatesInstalled()) return; // NativeUpdater.java checks and installs by itself
    if (!(await hasVerifiedInstallFlow()) || !(await selfUpdateSupported())) return;
    const status = await checkApkUpdate();
    const code = status.apkVersionCode;
    if (!status.updateAvailable || !status.apkUrl || !status.apkSha256 || !code) return;
    if (stagedApkVersion === code) return;
    const [triedCode, triedAt] = (readLocal(AUTO_APK_TRIED_KEY) || '').split(':').map(Number);
    if (triedCode === code && now - (triedAt || 0) < AUTO_APK_RETRY_MS) return;
    const permission = await getApkInstallPermission();
    if (permission.known && !permission.allowed) return; // Settings shows "Allow updates"
    writeLocal(AUTO_APK_TRIED_KEY, `${code}:${now}`);
    await downloadApkWithProgress(status.apkUrl, status.apkSha256, () => {});
    stagedApkVersion = code;
    console.log(`[AppUpdater] APK ${code} downloaded; installs when the app is in the background`);
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
      await installStagedApk();
    }
  } catch (err) {
    console.warn('[AppUpdater] Automatic APK update failed:', err);
  } finally {
    autoApkRunning = false;
  }
}

/**
 * An APK older than the self-updating build hands the update to Android's
 * installer screen, which Jarvis Guard covers as tampering on a child's
 * phone: those builds are left to update from Settings.
 */
async function nativeUpdatesInstalled(): Promise<boolean> {
  const plugin = getApkInstallPlugin();
  if (!plugin || typeof plugin.backgroundUpdates !== 'function') return false;
  try {
    return (await plugin.backgroundUpdates()).native === true;
  } catch {
    return false;
  }
}

async function selfUpdateSupported(): Promise<boolean> {
  const plugin = getApkInstallPlugin();
  if (!plugin || typeof plugin.selfUpdateSupported !== 'function') return false;
  try {
    return (await plugin.selfUpdateSupported()).supported === true;
  } catch {
    return false;
  }
}

/** Install the APK `autoUpdateApk` downloaded, unless something is busy. */
export async function installStagedApk(): Promise<void> {
  if (stagedApkVersion === null || updateBusy()) return;
  try {
    await installVerifiedApk();
    stagedApkVersion = null;
  } catch (err) {
    console.warn('[AppUpdater] Could not install the downloaded APK:', err);
  }
}

/** Test hook. */
export function __resetAutoApk(): void {
  stagedApkVersion = null;
  autoApkRunning = false;
  updateBusy = () => false;
}


/**
 * "v1.7.0 | build 799 | 39a8de3": the version name alone does not tell two builds apart (the
 * name changes only on a release, the build number on every APK), so all three are shown.
 * Parts that are unknown are left out.
 */
export function buildLabel(version?: string, build?: number, gitSha?: string): string {
  const parts: string[] = [];
  if (version) parts.push(`v${version.replace(/^v/, '')}`);
  if (typeof build === 'number' && build > 0) parts.push(`build ${build}`);
  if (gitSha && gitSha !== 'unknown') parts.push(gitSha.slice(0, 9));
  return parts.join(' | ') || '...';
}
