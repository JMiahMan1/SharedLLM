package com.jarvisos.app;

import android.app.AlertDialog;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.KeyEvent;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.widget.Toast;
import com.getcapacitor.BridgeActivity;
import com.getcapacitor.Plugin;
import com.jarvisos.app.widgets.WidgetApi;
import com.jarvisos.app.widgets.WidgetUpdater;

public class MainActivity extends BridgeActivity {
    /** A launcher alias stays on its intent across recreations; open its section only once. */
    static final String EXTRA_SECTION_OPENED = "com.jarvisos.app.EXTRA_SECTION_OPENED";
    /** A Drop In call that arrived on a locked phone is showing over the lock screen. */
    private boolean dropInOverLock = false;
    /** The kiosk hardware plugin, obtained after the bridge exists. */
    private KioskHardwarePlugin kioskHardwarePlugin;
    /**
     * Jarvis mode (opened from the screen-time lock) started or ended: show over
     * Android's lock screen or stop, and tell the web app which parts are open.
     */
    private final Runnable onJarvisModeChange = () -> {
        applyOverLockScreen();
        GuardPlugin.notifyLockedMode(this);
    };

    @Override
    public void onCreate(Bundle savedInstanceState) {
        // Capacitor 8: bridge is created inside super.onCreate() via load().
        // registerPlugin() only queues on the builder; after super.onCreate()
        // the bridge already exists, so late plugins are dropped and JS gets
        // "plugin is not implemented on android".
        registerPlugin(StepCounterPlugin.class);
        registerPlugin(StepSyncPlugin.class);
        registerPlugin(BelovedRemindersPlugin.class);
        registerPlugin(TokenBridgePlugin.class);
        registerPlugin(ApkInstallPlugin.class);
        registerPlugin(LocationTrackingPlugin.class);
        registerPlugin(PushPlugin.class);
        registerPlugin(JarvisMediaPlugin.class);
        registerPlugin(SystemBarsPlugin.class);
        registerPlugin(PhoneUsagePlugin.class);
registerPlugin(MediaSessionPlugin.class);
registerPlugin(CommsPlugin.class);
        registerPlugin(PhotoScanPlugin.class);
        registerPlugin(PhotoBackupPlugin.class);
        registerPlugin(GuardPlugin.class);
        registerPlugin(HealthConnectPlugin.class);
        registerPlugin(DeviceInfoPlugin.class);
        registerPlugin(DropInPlugin.class);
        registerPlugin(JarvisAssistPlugin.class);
        registerPlugin(KioskHardwarePlugin.class);
        registerPlugin(BleBeaconPlugin.class);
        registerPlugin(VehicleBluetoothPlugin.class);
        registerPlugin(ProximityPlugin.class);
        registerPlugin(NearbyPlugin.class);
        registerPlugin(FamilyMeshPlugin.class);
        registerPlugin(OfflineModePlugin.class);
        registerPlugin(OwnSyncPlugin.class);
        registerPlugin(SaveFilePlugin.class);
        registerPlugin(SecureWindowPlugin.class);
        registerPlugin(DeviceUnlockPlugin.class);
        registerPlugin(PrivatePreviewPlugin.class);
        registerPlugin(ChatShortcutPlugin.class);
        registerPlugin(KeyboardMediaPlugin.class);
        registerPlugin(AppIconsPlugin.class);
        registerPlugin(ShareTargetPlugin.class);
        super.onCreate(savedInstanceState);
        kioskHardwarePlugin = getKioskHardwarePlugin();
        // The chat's inline video players keep their own iframe navigations
        // (PlayerFrameRules); everything else is Capacitor's as before.
        getBridge().setWebViewClient(new PlayerFrameWebViewClient(getBridge()));

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            getWindow().setDecorFitsSystemWindows(false);
            WindowInsetsController controller = getWindow().getInsetsController();
            if (controller != null) {
                controller.setSystemBarsBehavior(
                    WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                );
            }
        } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
            );
        }

        getWindow().setStatusBarColor(Color.TRANSPARENT);
        getWindow().setNavigationBarColor(Color.TRANSPARENT);

        configureWebView();
        maybeConfirmGarage(getIntent());
        maybeShowOverLockScreen(getIntent());
        GuardService.addJarvisModeListener(onJarvisModeChange);
        applyOverLockScreen();
        SelfUpdate.maybeContinue(this, getIntent());
        maybeOpenPath(getIntent());
        maybeAcceptShare(getIntent());
        if (savedInstanceState == null) {
            maybeOpenDefaultStartRoute(getIntent());
        }
        // Signed in already: keep notifications flowing.
        PushService.start(this);
        // Put the local timer alarms back and flush any callbacks queued while
        // the app was gone.
        LocalTimerAlarms.reschedule(this);
        // Screen time, calls and texts, and new photos keep collecting while
        // the app is closed (only when someone is signed in; BackgroundWork).
        if (BackgroundWork.ensureScheduled(this)) {
            // How collection is going on this phone, for the parents.
            DeviceHealth.reportAsync(this);
        }
        // New APKs install themselves while the app is closed (NativeUpdater).
        AppUpdateWorker.schedule(this);
    }

    @Override
    public void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (intent != null) {
            setIntent(intent);
            maybeConfirmGarage(intent);
            maybeShowOverLockScreen(intent);
            applyOverLockScreen();
            SelfUpdate.maybeContinue(this, intent);
            maybeOpenPath(intent);
            maybeAcceptShare(intent);
        }
    }

    /**
     * A drop-in that could not reach a running WebView opens the call page
     * here; it shows over the lock screen and wakes the display for the call
     * only (DropInPlugin.ended turns this off again through {@link #dropInEnded}).
     */
    private void maybeShowOverLockScreen(Intent intent) {
        if (intent == null || !intent.getBooleanExtra(DropInCall.EXTRA_DROP_IN, false)) return;
        intent.removeExtra(DropInCall.EXTRA_DROP_IN);
        dropInOverLock = true;
        applyOverLockScreen();
    }

    /** The web app's Drop In call ended: only the call's hold on the lock screen goes. */
    void dropInEnded() {
        dropInOverLock = false;
        applyOverLockScreen();
    }

    /**
     * Whether this activity shows over Android's lock screen now: during a
     * Drop In call that arrived while locked, or while Jarvis is open from the
     * screen-time lock (LockedJarvisRules). It never dismisses the keyguard, so
     * Home, Recents or another app still meet the lock.
     */
    private void applyOverLockScreen() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O_MR1) return;
        boolean jarvisMode = GuardService.jarvisModeActive(this);
        setShowWhenLocked(LockedJarvisRules.showWhenLocked(dropInOverLock, jarvisMode));
        setTurnScreenOn(LockedJarvisRules.turnScreenOn(dropInOverLock));
    }

    /**
     * A home-screen tap that would open the garage while away routes here
     * (jarvis://confirm-garage) because a widget tap cannot show a dialog itself.
     */
    private void maybeConfirmGarage(Intent intent) {
        if (intent == null || intent.getData() == null) return;
        if (!"jarvis".equals(intent.getData().getScheme())) return;
        if (!"confirm-garage".equals(intent.getData().getHost())) return;
        final String entity = intent.getStringExtra(WidgetUpdater.EXTRA_ENTITY);
        final String service = intent.getStringExtra(WidgetUpdater.EXTRA_SERVICE);
        // Consume the deep link so a recreate does not ask a second time.
        intent.setData(null);
        intent.removeExtra(WidgetUpdater.EXTRA_ENTITY);
        intent.removeExtra(WidgetUpdater.EXTRA_SERVICE);
        if (entity == null || entity.isEmpty()) return;
        try {
            new AlertDialog.Builder(this)
                .setTitle("Open garage?")
                .setMessage("You appear to be away from home. Open " + entity + " anyway?")
                .setPositiveButton("Open", (d, which) -> runGarageCommand(entity, service))
                .setNegativeButton("Cancel", null)
                .show();
        } catch (Exception e) {
            Toast.makeText(this, "Could not ask for confirmation", Toast.LENGTH_SHORT).show();
        }
    }

    /** Flavor-configured default route for standalone split APKs (e.g. beloved/family). */
    private void maybeOpenDefaultStartRoute(Intent intent) {
        if (intent == null || getBridge() == null) return;
        if (intent.getBooleanExtra(EXTRA_SECTION_OPENED, false)) return;
        if (intent.hasExtra(PushNotifier.EXTRA_OPEN_PATH)) return;
        android.net.Uri data = intent.getData();
        if (data != null && data.toString().startsWith(DeepLink.OPEN_URI_PREFIX + "/")) return;
        String route;
        try {
            route = getString(R.string.jarvis_default_start_route);
        } catch (Exception ignored) {
            return;
        }
        if (route == null) return;
        route = route.trim();
        if (route.isEmpty() || !route.startsWith("/")) return;
        com.getcapacitor.PluginHandle handle = getBridge().getPlugin("ChatNotify");
        if (handle != null && handle.getInstance() instanceof PushPlugin) {
            ((PushPlugin) handle.getInstance()).open(route);
        }
    }

    /**
     * A share from another app (plain text): hold it for the web side's
     * "Share to" sheet. The text is never opened as a link and never acted on
     * here; it is handed over once (ShareTargetPlugin marks the intent).
     */
    private void maybeAcceptShare(Intent intent) {
        ShareTargetPlugin.accept(this, intent);
    }

    /** A notification tap or a chat's home-screen shortcut carries the page to open (a chat, the player). */
    private void maybeOpenPath(Intent intent) {
        if (intent == null) return;
        // The extra, else the jarvis://open/... data URI the notification set: both
        // carry the page and the item (DeepLink), whether the app was running,
        // started cold by the tap, or opened once the phone was unlocked.
        android.net.Uri data = intent.getData();
        String dataUri = data == null ? null : data.toString();
        String path = DeepLink.fromIntent(intent.getStringExtra(PushNotifier.EXTRA_OPEN_PATH), dataUri);
        boolean fromDeepLink = !path.isEmpty();
        if (!fromDeepLink && !intent.getBooleanExtra(EXTRA_SECTION_OPENED, false)) {
            // A launcher icon is an activity-alias of this activity: its component
            // says which app was tapped (AppSections). Open it like a notification.
            String className = intent.getComponent() == null
                    ? null
                    : intent.getComponent().getClassName();
            path = AppSections.routeForComponent(className);
            if (!path.isEmpty()) intent.putExtra(EXTRA_SECTION_OPENED, true);
        }
        if (path.isEmpty() || getBridge() == null) return;
        // Consumed, so a recreate (rotation, theme change) does not open it again.
        if (fromDeepLink) {
            intent.removeExtra(PushNotifier.EXTRA_OPEN_PATH);
            if (dataUri != null && dataUri.startsWith(DeepLink.OPEN_URI_PREFIX + "/")) intent.setData(null);
        }
        com.getcapacitor.PluginHandle handle = getBridge().getPlugin("ChatNotify");
        if (handle != null && handle.getInstance() instanceof PushPlugin) {
            ((PushPlugin) handle.getInstance()).open(path);
        }
    }

    private void runGarageCommand(String entity, String service) {
        final Context app = getApplicationContext();
        final String resolved = service == null || service.isEmpty() ? "turn_on" : service;
        WidgetUpdater.onBackground(() -> {
            try {
                int dot = entity.indexOf('.');
                String domain = dot > 0 ? entity.substring(0, dot) : "";
                WidgetApi.haService(app, domain, resolved, entity);
                WidgetUpdater.onMain(() -> Toast.makeText(app,
                    "✓ " + resolved + " to " + entity, Toast.LENGTH_SHORT).show());
            } catch (Exception e) {
                final String msg = e.getMessage() != null ? e.getMessage() : "Command failed";
                WidgetUpdater.onMain(() -> Toast.makeText(app,
                    "✕ " + msg, Toast.LENGTH_SHORT).show());
            }
            WidgetUpdater.requestAll(app);
        });
    }

    @Override
    public void onStart() {
        super.onStart();
        configureWebView();
    }

    @Override
    public void onResume() {
        super.onResume();
        configureWebView();
        PushNotifier.appVisible = true;
        applyOverLockScreen();
        AlarmRingActivity.openIfRinging(this);
        // The web app may have missed a change while in the background.
        GuardPlugin.notifyLockedMode(this);
        offerTimeTile();
        offerAssistTile();
        // Coming back to Jarvis is a good moment to look for a new version.
        NativeUpdater.checkSoon(this, 60_000L);
    }

    @Override
    public void onStop() {
        // Leaving Jarvis (Home, Recents, another app, the screen going off)
        // ends Jarvis mode: it stops showing over the lock screen, and the
        // guard's lock or Android's keyguard is what the child meets next.
        // A Drop In call keeps its own hold until it ends.
        if (!isChangingConfigurations() && GuardService.jarvisModeActive(this)) {
            GuardService.endJarvisFromLock(this);
        }
        super.onStop();
    }

    @Override
    public void onDestroy() {
        if (kioskHardwarePlugin != null) kioskHardwarePlugin.handleOnDestroy();
        GuardService.removeJarvisModeListener(onJarvisModeChange);
        super.onDestroy();
    }

    /** Lazily look up the KioskHardware plugin, in case the bridge was not ready
     *  during {@link #onCreate} (M-4). */
    private KioskHardwarePlugin getKioskHardwarePlugin() {
        if (kioskHardwarePlugin != null) return kioskHardwarePlugin;
        if (getBridge() == null) return null;
        com.getcapacitor.PluginHandle handle = getBridge().getPlugin("KioskHardware");
        if (handle != null && handle.getInstance() instanceof KioskHardwarePlugin) {
            kioskHardwarePlugin = (KioskHardwarePlugin) handle.getInstance();
        }
        return kioskHardwarePlugin;
    }

    public boolean dispatchKeyEvent(KeyEvent event) {
        // Intercept physical volume/mute keys only when kiosk hardware
        // interception is enabled, so normal phone buttons still work outside
        // kiosk mode.
        KioskHardwarePlugin plugin = getKioskHardwarePlugin();
        if (plugin != null && plugin.isInterceptionEnabled()) {
            int keyCode = event.getKeyCode();
            if (keyCode == KeyEvent.KEYCODE_VOLUME_UP
                    || keyCode == KeyEvent.KEYCODE_VOLUME_DOWN
                    || keyCode == KeyEvent.KEYCODE_MUTE
                    || keyCode == KeyEvent.KEYCODE_VOLUME_MUTE) {
                boolean isDown = event.getAction() == KeyEvent.ACTION_DOWN;
                int repeatCount = event.getRepeatCount();
                KioskButtonRules.Action action = plugin.onHardwareKey(keyCode, isDown, repeatCount,
                        SystemClock.elapsedRealtime());
                // M-4: only consume events that KioskButtonRules actually handles.
                // Pass through long-press single volume holds (repeatCount > 0,
                // action NONE, not in a Vol+/Vol- chord) so holding Volume Up/Down
                // smoothly ramps volume via the system instead of being swallowed.
                if (repeatCount > 0 && action == KioskButtonRules.Action.NONE) {
                    return super.dispatchKeyEvent(event);
                }
                return true; // consumed by the kiosk bridge
            }
        }
        return super.dispatchKeyEvent(event);
    }

    /**
     * Once, on a child's phone with a time limit: Android's own "Add tile?"
     * prompt for the Screen time Quick Settings tile, so time left is one
     * swipe down from any app (Android 13+; older phones add it by hand).
     */
    /**
     * Offer the assistant tile the first time this phone runs the app. Android 13+
     * can ask once; a tile that is not offered (or is declined) can always be
     * added by hand from the shade.
     */
    private void offerAssistTile() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return;
        try {
            android.content.SharedPreferences p = GuardApi.prefs(this);
            // Not before there is a session: the dialog used to appear over the login
            // form on a brand-new phone, asking about a tile for an app that had not
            // been set up yet. The listing is offered once there is a key to talk with.
            String apiKey = p.getString("jarvis_api_key", "");
            if (apiKey == null || apiKey.isEmpty()) return;
            if (p.getBoolean("assist_tile_offered", false)) return;
            p.edit().putBoolean("assist_tile_offered", true).apply();
            // Fully qualified: MainActivity does not import these, and this file
            // must not grow imports for one shortcut offer.
            android.app.StatusBarManager bar = getSystemService(android.app.StatusBarManager.class);
            if (bar == null) return;
            bar.requestAddTileService(new android.content.ComponentName(this, AssistTileService.class), "Ask Jarvis",
                    android.graphics.drawable.Icon.createWithResource(this, R.drawable.ic_jarvis_tile),
                    getMainExecutor(), result -> { });
        } catch (Exception ignored) {
            // No shortcut offered; the tile is still in the shade's edit list.
        }
    }

    private void offerTimeTile() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return;
        try {
            if (!GuardApi.isProtected(this)) return;
            if (!com.jarvisos.app.widgets.ScreenTimeFormat.limited(GuardApi.lastStatus(this))) return;
            android.content.SharedPreferences p = GuardApi.prefs(this);
            if (p.getBoolean("time_tile_offered", false)) return;
            p.edit().putBoolean("time_tile_offered", true).apply();
            android.app.StatusBarManager bar = getSystemService(android.app.StatusBarManager.class);
            if (bar == null) return;
            bar.requestAddTileService(
                    new android.content.ComponentName(this, ScreenTimeTileService.class),
                    "Screen time",
                    android.graphics.drawable.Icon.createWithResource(this, R.drawable.mi_hourglass),
                    getMainExecutor(),
                    result -> { });
        } catch (Exception ignored) {
            // The tile can still be added by hand from the Quick Settings editor.
        }
    }

    @Override
    public void onPause() {
        PushNotifier.appVisible = false;
        super.onPause();
        // An update downloaded while Jarvis was on screen installs now.
        NativeUpdater.onAppHidden(this);
    }

    private void configureWebView() {
        try {
            if (getBridge() != null && getBridge().getWebView() != null) {
                WebView webView = getBridge().getWebView();
                WebSettings settings = webView.getSettings();
                // Allow audio streaming and playback without requiring synchronous user gestures
                // (required for Sendspin / Music Assistant WebSocket streaming audio)
                settings.setMediaPlaybackRequiresUserGesture(false);
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
                    settings.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
                }
            }
        } catch (Exception e) {
            // Guard against any lifecycle timing errors
        }
    }
}
