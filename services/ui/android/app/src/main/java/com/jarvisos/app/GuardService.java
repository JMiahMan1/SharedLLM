package com.jarvisos.app;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.ActivityManager;
import android.content.ComponentName;
import android.graphics.Bitmap;
import android.hardware.HardwareBuffer;
import android.hardware.camera2.CameraManager;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.session.MediaController;
import android.media.session.MediaSessionManager;
import android.media.session.PlaybackState;
import android.view.Display;
import android.view.KeyEvent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.VpnService;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.os.UserManager;
import android.provider.Settings;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;
import android.widget.Toast;

import androidx.core.content.ContextCompat;

import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/**
 * Jarvis's screen guard on a child's phone (Phase 11: time budgets, app
 * control, tamper resistance). An Accessibility service sees each window that
 * opens, so it can (1) cover any screen that would uninstall Jarvis or switch
 * its protection off with a parent-login screen, (2) cover the whole screen
 * with a parent-login lock while screen time is up, except for the
 * always-allowed apps (calls, texts, Jarvis), (3) close an app a parent blocked or whose own minutes are used up,
 * (4) keep an app installed since the guard started closed until a parent
 * approves it, (5) dismiss Android's permission dialog for a kind a parent
 * approves first, (6) warn a minute before a lock lands, and (7) keep the web
 * filter from being worked around (FilterBypass): close apps that get around
 * a DNS filter while it is on, cover the Private DNS dialog, put Android's VPN
 * prompt back when the filter was switched off, and tell the parents.
 *
 * Every visible window counts, not only the one in front: an app kept on
 * screen in split screen or picture-in-picture is closed like any other. A
 * phone start in which the guard never ran (safe mode) is reported at the
 * next normal start, and a second user or guest (which has no guard) is
 * reported as soon as it is seen.
 *
 * The rules come from the server's status (refreshed every minute, kept for
 * offline); GuardRules, InstallApprovals, PermissionGate and LockWarning make
 * every decision. On an adult's phone it does nothing.
 *
 * On a phone set up as a device owner (Layer 2, docs/HEALTH_HUB.md) it goes
 * further through DevicePolicyManager (DeviceOwnerGuard, decisions in pure
 * DeviceOwnerRules): the uninstall is blocked outright, safe boot and the
 * factory reset are disallowed, and a screen-time lock is Android's own lock
 * screen (lockNow) plus lock-task (kiosk) mode, which pins the child to the
 * guard screen. Without the device owner the lock is the full-screen
 * Accessibility overlay ({@link GuardOverlay}), which covers the launcher and
 * every other app so Home and Back cannot dismiss it. A parent's lock that
 * arrives by push is applied at once ({@link #refreshNow()}), not at the next
 * minute's refresh.
 *
 * (8) Video calls ({@link VideoCallRules}): while a child is on a video call
 * in a listed app, or on a listed site in a browser, a screenshot every few
 * seconds (the parents' interval, capped per call) goes in memory, downscaled,
 * to the same safety scanner photos use; and a parent's Video calls switch
 * closes listed sites in the browser (the apps are closed like any blocked
 * app, from the server's blocked list).
 */
public class GuardService extends AccessibilityService {

    private static final long REFRESH_SECONDS = 60;
    private static final long WARNING_CHECK_SECONDS = 10;
    /** How long Android takes to end a split screen before going home works on the whole screen. */
    private static final long SPLIT_SETTLE_MS = 400;
    /** How long Home takes to settle before a cover goes up over it. */
    private static final long COVER_AFTER_HOME_MS = 400;
    private ScheduledExecutorService refresher;
    private final Handler main = new Handler(Looper.getMainLooper());
    /**
     * The connected guard, so a push can ask it to re-check at once
     * ({@link #refreshNow()}); null while the Accessibility service is off.
     */
    private static volatile GuardService instance;
    private long lastCoverAt = 0;
    /** Apps installed since the guard started that a parent has not approved. */
    private volatile Set<String> awaitingApproval = Collections.emptySet();
    /** The app last in front: the one asking when a permission dialog opens. */
    private volatile String lastApp = "";
    /** Which of the 10/5/1-minute warnings were shown for the lock coming up. */
    private final LockWarning.Tracker warnings = new LockWarning.Tracker();
    /** The ten- and five-minute warning dialog; created on first use. */
    private TimePanelOverlay timePanel;
    private BroadcastReceiver installs;
    /** Screen on and unlock: re-read the status at once ({@link #refreshOnWake()}). */
    private BroadcastReceiver wakes;
    /** A network coming back: re-read the status at once ({@link #refreshOnWake()}). */
    private ConnectivityManager.NetworkCallback networkBack;
    /** When a wake last set off a status read (GuardRules.wakeRefreshDue). */
    private volatile long lastWakeRefreshAt = 0L;
    /** Installed apps that get around the web filter (FilterBypass.apps). */
    private volatile Set<String> bypassApps = Collections.emptySet();
    /**
     * Layer 2: whether Android's lock screen has already been put up for the
     * screen-time lock in force, so it goes up once per lock and not every refresh
     * (which would re-lock the child away from the screen where they ask a parent).
     */
    private volatile boolean hardLocked = false;
    /**
     * True only after the child explicitly tapped "Open Jarvis" on the lock
     * screen, and reset as soon as they leave Jarvis or a new lock arrives.
     * That way, locking a device while Jarvis is already open still shows the
     * lock screen immediately.
     */
    private static volatile boolean jarvisAllowedFromLock = false;
    /** When "Open Jarvis" was tapped: the locked app can stay focused for a moment while Jarvis starts. */
    private static volatile long jarvisAllowedAt = 0L;
    private static final long JARVIS_LAUNCH_GRACE_MS = 3000L;
    /**
     * Told on the main thread whenever Jarvis mode starts or ends
     * ({@link #jarvisModeActive}): MainActivity shows over the lock screen or
     * stops, and the web app switches its locked mode on or off.
     */
    private static final java.util.concurrent.CopyOnWriteArrayList<Runnable> jarvisModeListeners =
            new java.util.concurrent.CopyOnWriteArrayList<>();
    /** Jarvis mode as last announced, so listeners hear each change once. */
    private static volatile boolean jarvisModeAnnounced = false;
    /**
     * A second user or guest was seen on this protected phone (reported once
     * per guard run): that user has no Jarvis and no guard, so it is a way out.
     */
    private volatile boolean multiUserReported = false;
    /**
     * The full-screen lock on a phone that is not a device owner
     * ({@link GuardOverlay}): a lock that covers the whole screen, home
     * included, and stays put when the child presses Home or Back. Created on
     * first use; never used on a device owner (that gets Android's own lock
     * screen and lock-task mode instead).
     */
    private GuardOverlay lockOverlay;
    /** How often the guard looks for a video call (cheap: the window list, the audio mode). */
    private static final long VIDEO_CHECK_SECONDS = 5;
    private final VideoCallRules.Tracker videoCalls = new VideoCallRules.Tracker();
    /** The host each browser last showed in its address bar, kept while that browser is in front. */
    private final Map<String, String> browserHosts = new HashMap<>();
    /** Cameras another app has open now (CameraManager's availability callback). */
    private final Set<String> camerasInUse = ConcurrentHashMap.newKeySet();
    private CameraManager.AvailabilityCallback cameraWatch;
    /** Encodes and uploads video call frames, one at a time, off the main thread. */
    private ExecutorService frameSender;
    /**
     * The audio focus held for as long as a screen-time lock is in force, so an
     * app that ignores its media session still stops when the lock lands. Never
     * held during a call.
     */
    private AudioFocusRequest lockMediaFocus;
    private final AudioManager.OnAudioFocusChangeListener lockMediaFocusListener = change -> {
        // Another app took focus (a player started, or Jarvis is speaking).
        // Keep the lock's claim honest; the next tick or session change takes
        // it back unless an exempt app is the one playing.
        if (change == AudioManager.AUDIOFOCUS_LOSS
                || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT
                || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK) {
            lockMediaFocusHeld = false;
        }
    };
    private volatile boolean lockMediaFocusHeld = false;
    /** A media session changed: stop a resumed one at most this often. */
    private static final long MEDIA_STOP_GAP_MS = 1500L;
    /** The cover can go up over and over; close what it covered at most this often. */
    private static final long LOCK_MEDIA_CLOSE_GAP_MS = 3000L;
    private volatile long lastMediaStopAt = 0L;
    private long lastLockMediaCloseAt = 0L;

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        instance = this;
        refresher = Executors.newSingleThreadScheduledExecutor();
        frameSender = Executors.newSingleThreadExecutor();
        watchCameras();
        refresher.scheduleWithFixedDelay(() -> main.post(this::checkVideoCall),
                VIDEO_CHECK_SECONDS, VIDEO_CHECK_SECONDS, TimeUnit.SECONDS);
        refresher.execute(this::checkBoots);
        refresher.scheduleWithFixedDelay(this::tick, 0, REFRESH_SECONDS, TimeUnit.SECONDS);
        refresher.scheduleWithFixedDelay(() -> main.post(this::checkWarning),
                WARNING_CHECK_SECONDS, WARNING_CHECK_SECONDS, TimeUnit.SECONDS);
        // A new install is held at once, not at the next refresh.
        installs = new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                if (refresher != null) refresher.execute(() -> {
                    checkInstalls();
                    checkFilterBypass();
                    main.post(GuardService.this::checkCurrentWindow);
                });
            }
        };
        IntentFilter filter = new IntentFilter(Intent.ACTION_PACKAGE_ADDED);
        filter.addDataScheme("package");
        ContextCompat.registerReceiver(this, installs, filter, ContextCompat.RECEIVER_NOT_EXPORTED);
        watchWakes();
    }

    /**
     * Re-read the status the moment the phone wakes or gets a network back.
     * Time a parent gives while the phone sleeps or is offline (a bonus, an
     * approved chore, a rule change) cannot reach it by push, and the push
     * stream does not replay it; the minute timer also stops while the phone
     * sleeps. Without this, a phone woken at bedtime kept its old "time is up"
     * lock for up to a minute of use, long enough for a child to ask for the
     * time a parent had already given.
     */
    private void watchWakes() {
        wakes = new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                refreshOnWake();
            }
        };
        IntentFilter screen = new IntentFilter(Intent.ACTION_SCREEN_ON);
        screen.addAction(Intent.ACTION_USER_PRESENT);
        ContextCompat.registerReceiver(this, wakes, screen, ContextCompat.RECEIVER_NOT_EXPORTED);
        try {
            networkBack = new ConnectivityManager.NetworkCallback() {
                @Override
                public void onAvailable(Network network) {
                    refreshOnWake();
                }
            };
            ((ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE)).registerDefaultNetworkCallback(networkBack);
        } catch (Exception e) {
            networkBack = null; // the screen-on read and the minute timer still run
        }
    }

    /** One status read for a wake, however many wake events arrive together. */
    private void refreshOnWake() {
        long now = System.currentTimeMillis();
        if (!GuardRules.wakeRefreshDue(now, lastWakeRefreshAt)) return;
        lastWakeRefreshAt = now;
        refreshNow();
    }

    /**
     * One refresh: read the server's status, re-apply the device-owner
     * enforcement, and re-check the screen in front. Runs on the refresher
     * thread every {@link #REFRESH_SECONDS}, and at once when a push says a
     * parent's lock or unlock has just landed ({@link #refreshNow()}).
     */
    private void tick() {
        if (GuardApi.refreshStatus(this)) {
            GuardApi.reportOfflineUnlockIfDue(this);
            GuardApi.flushTamper(this);
            GuardLockLog.flush(this);
        }
        checkInstalls();
        // Whether the screen-time lock is in force now. Decided before the
        // device-owner pass so a lock that just lifted gives back the apps it
        // suspended for its media stop in the same pass.
        boolean nowLocked = GuardApi.isProtected(this) && GuardApi.isLocked(this) && !GuardApi.isUnlocked(this);
        if (!nowLocked && !GuardApi.lockMediaSuspendPackages(this).isEmpty()) {
            GuardApi.setLockMediaSuspendPackages(this, Collections.emptySet());
        }
        // Layer 2: re-apply the device-owner enforcement (uninstall block,
        // user restrictions, always-on VPN, suspended packages, remote
        // uninstall, and COSU kiosk allowlist) while this is a device owner,
        // and put Android's own lock screen up once when a screen-time lock
        // starts (the Accessibility cover below is then the way back in).
        DeviceOwnerGuard.enforce(this, awaitingApproval, GuardNotices.userApps(this));
        boolean lockStarted = nowLocked && !hardLocked;
        if (lockStarted) {
            if (DeviceOwnerGuard.canLockNow(this)) {
                DeviceOwnerGuard.lockNow(this);
            } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                try {
                    performGlobalAction(GLOBAL_ACTION_LOCK_SCREEN);
                } catch (Exception ignored) {
                    // Fallback to full-screen overlay only.
                }
            }
        }
        hardLocked = nowLocked;
        GuardLockLog.lockChanged(this, nowLocked, GuardApi.lockReason(this));
        // Layer 2: a remote wipe a parent queued (Phase 12 MDM) erases the
        // phone. Only a device owner may, so the pure decision gates it.
        if (DeviceOwnerRules.shouldWipe(DeviceOwnerGuard.isOwner(this), GuardApi.wipeRequested(this))) {
            DeviceOwnerGuard.wipeData(this);
        }
        syncWebFilter();
        checkFilterBypass();
        checkMultiUser();
        // A lock that starts while the child is already in an app, and the
        // full-screen lock overlay kept in step with the window in front.
        main.post(() -> {
            if (nowLocked) {
                if (lockStarted) {
                    GuardLockLog.noteMediaStopped(this, enforceLockMedia(true));
                    GuardLockLog.flush(this);
                } else {
                    stopResumedLockedMedia();
                }
            } else {
                releaseLockMedia();
            }
            checkCurrentWindow();
            syncLockOverlay();
        });
    }

    /**
     * A parent's lock or unlock just arrived by push: refresh the status and
     * re-check the screen at once, instead of waiting up to
     * {@link #REFRESH_SECONDS} for the next tick. Does nothing when the
     * Accessibility guard is not connected, since then there is no cover to
     * raise or take down.
     */
    static void refreshNow() {
        GuardService s = instance;
        if (s == null || s.refresher == null) return;
        s.refresher.execute(s::tick);
    }

    /**
     * A media session changed ({@link MediaSessionListenerService}): an app
     * that went back to playing behind the lock is stopped again at once, not
     * at the next minute's refresh. Throttled: pausing a session changes its
     * state and comes back through the same listener.
     */
    static void onMediaSessionChanged() {
        GuardService s = instance;
        if (s == null) return;
        long now = System.currentTimeMillis();
        if (now - s.lastMediaStopAt < MEDIA_STOP_GAP_MS) return;
        s.lastMediaStopAt = now;
        s.main.post(s::stopResumedLockedMedia);
    }

    /** Called when a new lock or pause arrives so the lock screen immediately covers Jarvis too. */
    static void onFreshLock(Context context) {
        jarvisAllowedFromLock = false;
        GuardService s = instance;
        if (s != null) {
            s.hardLocked = false;
        }
        final Context app = context.getApplicationContext();
        new Handler(Looper.getMainLooper()).post(() -> announceJarvisMode(app));
    }

    /**
     * Called when the user explicitly taps "Open Jarvis" on the lock screen,
     * on the main thread and before Jarvis is started, so MainActivity is
     * already allowed over Android's lock screen when it comes forward.
     */
    static void allowJarvisFromLock(Context context) {
        jarvisAllowedAt = System.currentTimeMillis();
        jarvisAllowedFromLock = true;
        announceJarvisMode(context);
    }

    /**
     * The child left Jarvis while it was open from the lock (MainActivity
     * stopped): Jarvis mode ends, so the lock (or Android's keyguard) is in
     * front again and opening Jarvis needs the lock's button once more.
     */
    static void endJarvisFromLock(Context context) {
        jarvisAllowedFromLock = false;
        announceJarvisMode(context);
    }

    /** Whether Jarvis is open from the lock now: shown over the lock, the rest of the phone locked. */
    static boolean jarvisModeActive(Context context) {
        return LockedJarvisRules.active(jarvisAllowedFromLock, GuardApi.isProtected(context),
                GuardApi.isLocked(context), GuardApi.isUnlocked(context));
    }

    static void addJarvisModeListener(Runnable listener) {
        if (listener != null) jarvisModeListeners.addIfAbsent(listener);
    }

    static void removeJarvisModeListener(Runnable listener) {
        jarvisModeListeners.remove(listener);
    }

    /** Tell the listeners when Jarvis mode changed since the last time. Main thread only. */
    private static void announceJarvisMode(Context context) {
        boolean now = jarvisModeActive(context);
        if (now == jarvisModeAnnounced) return;
        jarvisModeAnnounced = now;
        for (Runnable listener : jarvisModeListeners) {
            try {
                listener.run();
            } catch (Exception ignored) {
                // One listener failing must not keep the others from hearing it.
            }
        }
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
        if (event == null) return;
        if (event.getEventType() == AccessibilityEvent.TYPE_WINDOWS_CHANGED) {
            // A window joined or left the screen (split screen, picture-in-picture).
            checkVisibleWindows();
            return;
        }
        if (event.getEventType() != AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED) return;
        CharSequence pkg = event.getPackageName();
        CharSequence cls = event.getClassName();
        StringBuilder text = new StringBuilder();
        for (CharSequence t : event.getText()) text.append(t).append(' ');
        collectText(getRootInActiveWindow(), text, 0);
        String p = pkg == null ? "" : pkg.toString();
        String c = cls == null ? "" : cls.toString();
        if (holdPermission(p, c, text.toString())) return;
        act(p, c, text.toString());
    }

    private void checkCurrentWindow() {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null || root.getPackageName() == null) return;
        StringBuilder text = new StringBuilder();
        collectText(root, text, 0);
        act(root.getPackageName().toString(), "", text.toString());
    }

    private GuardRules.Action decide(String pkg, String cls, String text, String launcher) {
        return GuardRules.decide(
                GuardApi.isProtected(this), GuardApi.isLocked(this), GuardApi.isUnlocked(this),
                pkg, cls, text, GuardApi.alwaysAllowed(this), launcher, GuardApi.blockedApps(this),
                awaitingApproval, GuardApi.webFilterWanted(this), bypassApps,
                GuardApi.kioskMode(this), GuardApi.kioskApps(this), SelfUpdate.inProgress(this),
                InstallGrace.inProgress(this));
    }

    /** The window in front just changed. */
    private void act(String pkg, String cls, String text) {
        // Keep the full-screen lock in step with the window in front, even when
        // it is one the lock leaves alone (home, calls, Jarvis).
        syncLockOverlay();
        String launcher = launcherPackage();
        GuardRules.Action action = decide(pkg, cls, text, launcher);
        if (action == GuardRules.Action.ALLOW) {
            GuardLockLog.appAllowed(this, pkg);
            if (isAnApp(pkg, launcher)) lastApp = pkg;
            // The app in front is fine; one beside it or floating over it may not be.
            checkVisibleWindows();
            // A browser may be showing a video-call site (closed while the Video calls switch is on).
            checkVideoCall();
            return;
        }
        block(action, pkg, cls, text, GuardRules.clearFor(false, appWindows(visibleWindows())), null);
    }

    /**
     * Every app window on screen, not only the one in front: a blocked app
     * kept visible in split screen or picture-in-picture is closed too.
     */
    private void checkVisibleWindows() {
        // A window joined or left: the full-screen lock follows the one in front.
        syncLockOverlay();
        List<AccessibilityWindowInfo> windows = visibleWindows();
        int appWindows = appWindows(windows);
        String launcher = launcherPackage();
        for (AccessibilityWindowInfo w : windows) {
            if (w.getType() != AccessibilityWindowInfo.TYPE_APPLICATION) continue;
            AccessibilityNodeInfo root = w.getRoot();
            if (root == null || root.getPackageName() == null) continue;
            String pkg = root.getPackageName().toString();
            StringBuilder text = new StringBuilder();
            collectText(root, text, 0);
            GuardRules.Action action = decide(pkg, "", text.toString(), launcher);
            if (action == GuardRules.Action.ALLOW) continue;
            boolean pip = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && w.isInPictureInPictureMode();
            block(action, pkg, "", text.toString(), GuardRules.clearFor(pip, appWindows), root);
            return;
        }
    }

    /** Take a blocked window off the screen and show why. */
    private void block(GuardRules.Action action, String pkg, String cls, String text, GuardRules.Clear clear,
                       AccessibilityNodeInfo pipRoot) {
        if (action == GuardRules.Action.BLOCK_LOCKED) {
            // The lock covers the whole screen: the full-screen overlay on a
            // phone that is not a device owner (home included, and Home/Back
            // cannot leave it), or the cover activity pinned with lock-task mode
            // on a device owner. Either way there is nothing to clear or send
            // home, and no cover-per-screen-change throttle to respect. Media
            // is stopped again too: a video can keep playing behind the cover.
            GuardLockLog.noteMediaStopped(this, enforceLockMedia(false));
            if (DeviceOwnerGuard.isOwner(this)) {
                startCover(action, pkg);
            } else {
                syncLockOverlay();
            }
            return;
        }
        // An app whose own minutes ran out (or that a parent switched off): stop
        // its media and close it before the cover goes up, so YouTube's audio
        // and picture-in-picture do not continue behind the "app off" screen.
        // Other apps are left alone.
        if (action == GuardRules.Action.BLOCK_APP) {
            stopBlockedAppMedia(pkg);
        }
        long now = System.currentTimeMillis();
        if (now - lastCoverAt < 700) return; // one cover per screen change, not one per event
        lastCoverAt = now;
        if (action == GuardRules.Action.BLOCK_TAMPER) {
            String lowerText = text == null ? "" : text.toLowerCase(java.util.Locale.ROOT);
            String lowerCls = cls == null ? "" : cls.toLowerCase(java.util.Locale.ROOT);
            GuardRules.TamperReason reason = GuardRules.tamperReason(pkg, lowerCls, lowerText);
            String event = reason != null ? GuardRules.tamperEvent(reason) : "uninstall_attempt";
            String detail = (pkg == null ? "" : pkg) + " " + (cls == null ? "" : cls);
            GuardApi.reportTamper(this, event, detail.trim());
        }
        if (clear == GuardRules.Clear.EXIT_SPLIT) {
            // End the split first; going home straight away can leave the other half showing.
            performGlobalAction(GLOBAL_ACTION_TOGGLE_SPLIT_SCREEN);
            main.postDelayed(() -> {
                performGlobalAction(GLOBAL_ACTION_HOME);
                startCover(action, pkg);
            }, SPLIT_SETTLE_MS);
            return;
        }
        boolean dismissed = false;
        if (clear == GuardRules.Clear.DISMISS_PIP && pipRoot != null) {
            // Android's picture-in-picture window offers "dismiss" to accessibility services.
            dismissed = pipRoot.performAction(AccessibilityNodeInfo.ACTION_DISMISS);
        }
        if (action == GuardRules.Action.BLOCK_TAMPER && clear == GuardRules.Clear.HOME) {
            performGlobalAction(GLOBAL_ACTION_BACK);
        } else if (!dismissed) {
            performGlobalAction(GLOBAL_ACTION_HOME);
        }
        startCover(action, pkg);
    }

    /**
     * Layer 2: whether a screen-time lock should be Android's own lock screen now
     * (a device owner, on a protected phone, locked, and not inside a parent's
     * unlock window). The lock screen goes up once when a lock starts; after that
     * the Accessibility cover is the way back in, so calls, texts and Jarvis still
     * open. On a phone that is not a device owner this is always false and the
     * full-screen overlay ({@link #syncLockOverlay()}) is the whole of the lock.
     */
    private boolean hardLockWanted() {
        return DeviceOwnerRules.hardLock(DeviceOwnerGuard.isOwner(this), GuardApi.isProtected(this),
                GuardApi.isLocked(this), GuardApi.isUnlocked(this));
    }

    /** The guard's screen saying why, over whatever was closed. */
    private void startCover(GuardRules.Action action, String pkg) {
        String mode;
        switch (action) {
            case BLOCK_TAMPER:
                mode = GuardScreenActivity.MODE_TAMPER;
                break;
            case BLOCK_APP:
                mode = GuardScreenActivity.MODE_APP;
                break;
            case BLOCK_INSTALL:
                mode = GuardScreenActivity.MODE_INSTALL;
                break;
            case BLOCK_BYPASS:
                mode = GuardScreenActivity.MODE_BYPASS;
                break;
            default:
                mode = GuardScreenActivity.MODE_LOCKED;
        }
        startCover(mode, pkg, UnifiedPushDistributor.label(this, pkg));
    }

    private void startCover(String mode, String pkg, String label) {
        GuardLockLog.appBlocked(this, mode, pkg);
        Intent cover = new Intent(this, GuardScreenActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP)
                .putExtra(GuardScreenActivity.EXTRA_MODE, mode)
                .putExtra(GuardScreenActivity.EXTRA_PACKAGE, pkg)
                .putExtra(GuardScreenActivity.EXTRA_APP, label)
                .putExtra(GuardScreenActivity.EXTRA_DENIED,
                        InstallApprovals.denied(pkg, GuardApi.appApprovals(this)));
        startActivity(cover);
    }

    // --- video calls (VideoCallRules) -------------------------------------

    /**
     * Whether a video call screenshot can be taken on this phone now, for the
     * parents' Devices section: "ready", or why not. Android 11 (API 30) is
     * the first with Accessibility screenshots; the service must also hold
     * the screenshot capability (canTakeScreenshot in its configuration,
     * which Android grants when the guard is switched on).
     */
    static String videoCaptureSupport(Context context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return "android_too_old";
        GuardService s = instance;
        if (s == null) return "guard_off";
        try {
            AccessibilityServiceInfo info = s.getServiceInfo();
            if (info == null || (info.getCapabilities() & AccessibilityServiceInfo.CAPABILITY_CAN_TAKE_SCREENSHOT) == 0) {
                return "no_screenshot_capability";
            }
        } catch (Exception e) {
            return "no_screenshot_capability";
        }
        return "ready";
    }

    /** Keep track of cameras other apps have open: one sign a call has video. */
    private void watchCameras() {
        try {
            CameraManager cameras = (CameraManager) getSystemService(Context.CAMERA_SERVICE);
            if (cameras == null) return;
            cameraWatch = new CameraManager.AvailabilityCallback() {
                @Override
                public void onCameraAvailable(String cameraId) {
                    camerasInUse.remove(cameraId);
                }

                @Override
                public void onCameraUnavailable(String cameraId) {
                    camerasInUse.add(cameraId);
                }
            };
            cameras.registerAvailabilityCallback(cameraWatch, main);
        } catch (Exception ignored) {
            // No camera service: the audio mode alone says whether a call is on.
        }
    }

    /** Audio in communication (WebRTC and every VoIP app set it) or a camera open. */
    private boolean inCall() {
        try {
            AudioManager audio = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
            if (audio != null && audio.getMode() == AudioManager.MODE_IN_COMMUNICATION) return true;
        } catch (Exception ignored) {
            // Unreadable: fall through to the cameras.
        }
        return !camerasInUse.isEmpty();
    }

    // --- media when the screen-time lock lands (LockMediaRules) ------------

    /**
     * A screen-time lock just landed, or its cover went up: stop every media
     * session the lock does not leave alone, hold audio focus so apps that
     * ignore their session still lose audio, close what was playing, and
     * dismiss picture-in-picture. Main thread.
     */
    private Set<String> enforceLockMedia(boolean freshLock) {
        Set<String> touched = new LinkedHashSet<>();
        if (!GuardApi.isProtected(this) || !GuardApi.isLocked(this) || GuardApi.isUnlocked(this)) {
            releaseLockMedia();
            return touched;
        }
        List<MediaController> controllers = activeMediaSessions();
        Set<String> exempt = lockMediaExempt();
        boolean call = inCall();
        LockMediaRules.Plan plan = LockMediaRules.forLock(sessionsOf(controllers), exempt, call);
        stopMediaSessions(controllers, plan.stop, "stopped");
        touched.addAll(plan.stop);
        // Do not steal audio from an app the lock leaves alone (Jarvis speaking
        // from the lock, an always-allowed music app) or from a call.
        if (LockMediaRules.shouldHoldFocus(plan.holdFocus, call, exemptMediaPlaying(controllers, exempt))) {
            holdLockMediaFocus();
        } else {
            releaseLockMediaFocus();
        }
        if (call) return touched;
        if (freshLock) dispatchMediaPauseKey();
        // A floating video is dismissed every time the cover comes up, not
        // only when the slower close step below is due: picture-in-picture is
        // how a video keeps showing (and playing) over the lock.
        dismissPipWindows();
        long now = System.currentTimeMillis();
        if (now - lastLockMediaCloseAt < LOCK_MEDIA_CLOSE_GAP_MS) return touched;
        lastLockMediaCloseAt = now;
        Set<String> close = new LinkedHashSet<>(plan.close);
        // Apps in front (split screen, a floating window) are closed too, not
        // only the ones with a media session.
        close.addAll(visibleAppPackages());
        String front = frontAppPackage();
        if (!front.isEmpty()) close.add(front);
        close.removeAll(exempt);
        if (close.isEmpty()) return touched;
        performGlobalAction(GLOBAL_ACTION_HOME);
        Set<String> closed = new LinkedHashSet<>();
        for (String pkg : close) {
            if (pkg == null || pkg.isEmpty() || pkg.equals(GuardRules.OWN_PACKAGE)) continue;
            killApp(pkg);
            closed.add(pkg);
        }
        if (closed.isEmpty()) return touched;
        if (DeviceOwnerGuard.isOwner(this)) {
            // A device owner can suspend the app for the lock, which is
            // stronger than killing its background process. Merged with the
            // lock's own suspension list, so both come back on unlock.
            Set<String> suspended = new HashSet<>(GuardApi.lockMediaSuspendPackages(this));
            suspended.addAll(closed);
            GuardApi.setLockMediaSuspendPackages(this, suspended);
            DeviceOwnerGuard.enforce(this, awaitingApproval, GuardNotices.userApps(this));
        }
        // The lock_started event carries what this lock stopped and closed,
        // without ever using the tamper channel: a bedtime lock is not an alert.
        touched.addAll(closed);
        return touched;
    }

    /**
     * While the lock is in force: an app that went back to playing is paused and
     * stopped again. Runs on every tick and when a media session changes; own
     * audio (Jarvis opened from the lock) is exempt.
     */
    private void stopResumedLockedMedia() {
        if (!GuardApi.isProtected(this) || !GuardApi.isLocked(this) || GuardApi.isUnlocked(this)) return;
        if (inCall()) {
            // Never hold audio focus over a call, and never touch its apps.
            releaseLockMediaFocus();
            return;
        }
        List<MediaController> controllers = activeMediaSessions();
        Set<String> exempt = lockMediaExempt();
        LockMediaRules.Plan plan = LockMediaRules.forLock(sessionsOf(controllers), exempt, false);
        // Keep the lock's claim on audio even when nothing is playing: an app
        // that starts later has to come through the focus loss. An exempt app
        // (Jarvis speaking, an always-allowed player) keeps its own focus.
        if (LockMediaRules.shouldHoldFocus(true, false, exemptMediaPlaying(controllers, exempt))) {
            holdLockMediaFocus();
        } else {
            releaseLockMediaFocus();
        }
        Set<String> playing = new LinkedHashSet<>();
        for (MediaController controller : controllers) {
            if (controller == null) continue;
            String pkg = controller.getPackageName();
            if (pkg == null || !plan.stop.contains(pkg)) continue;
            PlaybackState state = controller.getPlaybackState();
            if (state != null && state.getState() == PlaybackState.STATE_PLAYING) playing.add(pkg);
        }
        if (playing.isEmpty()) return;
        stopMediaSessions(controllers, playing, "stopped again");
    }

    /**
     * One app is blocked: stop only that package's sessions and close only that
     * app, leaving other audio playing. A call is never interrupted.
     */
    private void stopBlockedAppMedia(String pkg) {
        if (pkg == null || pkg.isEmpty() || inCall()) return;
        List<MediaController> controllers = activeMediaSessions();
        LockMediaRules.Plan plan = LockMediaRules.forBlock(
                sessionsOf(controllers), pkg, lockMediaExempt(), false);
        stopMediaSessions(controllers, plan.stop, "stopped (app block)");
        dismissPipForPackage(pkg);
        if (plan.close.contains(pkg)) killApp(pkg);
    }

    /** The lock is gone: stop holding audio and give back the apps it suspended. */
    private void releaseLockMedia() {
        releaseLockMediaFocus();
        lastLockMediaCloseAt = 0L;
        if (!GuardApi.lockMediaSuspendPackages(this).isEmpty()) {
            GuardApi.setLockMediaSuspendPackages(this, Collections.emptySet());
            if (DeviceOwnerGuard.isOwner(this)) {
                DeviceOwnerGuard.enforce(this, awaitingApproval, GuardNotices.userApps(this));
            }
        }
    }

    private List<MediaController> activeMediaSessions() {
        try {
            MediaSessionManager manager = (MediaSessionManager) getSystemService(Context.MEDIA_SESSION_SERVICE);
            if (manager == null) return Collections.emptyList();
            ComponentName listener = new ComponentName(this, MediaSessionListenerService.class);
            List<MediaController> sessions = manager.getActiveSessions(listener);
            return sessions == null ? Collections.<MediaController>emptyList() : sessions;
        } catch (Exception e) {
            // Notification access withdrawn: there is nothing to stop this way.
            return Collections.emptyList();
        }
    }

    private static List<LockMediaRules.Session> sessionsOf(List<MediaController> controllers) {
        List<LockMediaRules.Session> out = new java.util.ArrayList<>();
        for (MediaController controller : controllers) {
            if (controller == null) continue;
            String pkg = controller.getPackageName();
            if (pkg == null || pkg.isEmpty()) continue;
            PlaybackState state = controller.getPlaybackState();
            out.add(new LockMediaRules.Session(
                    pkg, state != null && state.getState() == PlaybackState.STATE_PLAYING));
        }
        return out;
    }

    /** Whether an app the lock leaves alone is playing right now. */
    private static boolean exemptMediaPlaying(List<MediaController> controllers, Set<String> exempt) {
        for (MediaController controller : controllers) {
            if (controller == null) continue;
            String pkg = controller.getPackageName();
            if (pkg == null || !exempt.contains(pkg)) continue;
            PlaybackState state = controller.getPlaybackState();
            if (state != null && state.getState() == PlaybackState.STATE_PLAYING) return true;
        }
        return false;
    }

    /** Calls, telecom, the launcher, Jarvis, and whatever the parents always allow. */
    private Set<String> lockMediaExempt() {
        Set<String> exempt = new HashSet<>();
        exempt.add(GuardRules.OWN_PACKAGE);
        exempt.addAll(GuardRules.NEVER_LOCKED);
        exempt.addAll(GuardApi.alwaysAllowed(this));
        String launcher = launcherPackage();
        if (!launcher.isEmpty()) exempt.add(launcher);
        String dialer = DeviceOwnerGuard.defaultDialerPackage(this);
        if (dialer != null && !dialer.isEmpty()) exempt.add(dialer);
        return exempt;
    }

    private void stopMediaSessions(List<MediaController> controllers, Set<String> packages, String verb) {
        if (packages.isEmpty()) return;
        for (MediaController controller : controllers) {
            if (controller == null) continue;
            String pkg = controller.getPackageName();
            if (pkg == null || !packages.contains(pkg)) continue;
            try {
                MediaController.TransportControls controls = controller.getTransportControls();
                if (controls != null) {
                    controls.pause();
                    controls.stop();
                }
                android.util.Log.i(DeviceOwnerGuard.TAG, "lock media: " + verb + " " + pkg);
            } catch (Exception e) {
                android.util.Log.w(DeviceOwnerGuard.TAG, "lock media: could not " + verb + " " + pkg, e);
            }
        }
    }

    /**
     * Hold audio focus for the duration of the lock. Requested with a
     * sonification usage so it is not treated as the child starting music; a
     * call is never interrupted.
     */
    private void holdLockMediaFocus() {
        if (lockMediaFocusHeld || inCall()) return;
        try {
            AudioManager audio = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
            if (audio == null) return;
            int result;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                if (lockMediaFocus == null) {
                    AudioAttributes attributes = new AudioAttributes.Builder()
                            .setUsage(AudioAttributes.USAGE_ASSISTANCE_SONIFICATION)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                            .build();
                    lockMediaFocus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                            .setAudioAttributes(attributes)
                            .setOnAudioFocusChangeListener(lockMediaFocusListener)
                            .setWillPauseWhenDucked(true)
                            .build();
                }
                result = audio.requestAudioFocus(lockMediaFocus);
            } else {
                result = audio.requestAudioFocus(lockMediaFocusListener,
                        AudioManager.STREAM_MUSIC, AudioManager.AUDIOFOCUS_GAIN);
            }
            lockMediaFocusHeld = result == AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
            if (lockMediaFocusHeld) android.util.Log.i(DeviceOwnerGuard.TAG, "lock media: holding audio focus");
        } catch (Exception e) {
            android.util.Log.w(DeviceOwnerGuard.TAG, "lock media: could not take audio focus", e);
        }
    }

    private void releaseLockMediaFocus() {
        if (!lockMediaFocusHeld) return;
        try {
            AudioManager audio = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
            if (audio != null) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && lockMediaFocus != null) {
                    audio.abandonAudioFocusRequest(lockMediaFocus);
                } else {
                    audio.abandonAudioFocus(lockMediaFocusListener);
                }
            }
        } catch (Exception ignored) {
            // Focus goes away with the process anyway.
        }
        lockMediaFocusHeld = false;
        android.util.Log.i(DeviceOwnerGuard.TAG, "lock media: released audio focus");
    }

    /** Fallback for a player that ignores its media session: one pause key. */
    private void dispatchMediaPauseKey() {
        try {
            AudioManager audio = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
            if (audio == null) return;
            long at = SystemClock.uptimeMillis();
            audio.dispatchMediaKeyEvent(new KeyEvent(at, at,
                    KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_MEDIA_PAUSE, 0));
            audio.dispatchMediaKeyEvent(new KeyEvent(at, at,
                    KeyEvent.ACTION_UP, KeyEvent.KEYCODE_MEDIA_PAUSE, 0));
            android.util.Log.i(DeviceOwnerGuard.TAG, "lock media: sent pause key");
        } catch (Exception e) {
            android.util.Log.w(DeviceOwnerGuard.TAG, "lock media: pause key failed", e);
        }
    }

    private void killApp(String pkg) {
        try {
            ActivityManager manager = (ActivityManager) getSystemService(Context.ACTIVITY_SERVICE);
            if (manager != null) manager.killBackgroundProcesses(pkg);
            android.util.Log.i(DeviceOwnerGuard.TAG, "lock media: closed " + pkg);
        } catch (Exception e) {
            android.util.Log.w(DeviceOwnerGuard.TAG, "lock media: could not close " + pkg, e);
        }
    }

    /** The packages of every visible application window (split screen included). */
    private Set<String> visibleAppPackages() {
        Set<String> out = new LinkedHashSet<>();
        for (AccessibilityWindowInfo w : visibleWindows()) {
            if (w.getType() != AccessibilityWindowInfo.TYPE_APPLICATION) continue;
            AccessibilityNodeInfo root = w.getRoot();
            if (root == null || root.getPackageName() == null) continue;
            out.add(root.getPackageName().toString());
        }
        return out;
    }

    private void dismissPipWindows() {
        dismissPipForPackage(null);
    }

    private void dismissPipForPackage(String onlyPkg) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return;
        for (AccessibilityWindowInfo w : visibleWindows()) {
            if (w.getType() != AccessibilityWindowInfo.TYPE_APPLICATION || !w.isInPictureInPictureMode()) continue;
            AccessibilityNodeInfo root = w.getRoot();
            if (root == null || root.getPackageName() == null) continue;
            String pkg = root.getPackageName().toString();
            if (onlyPkg != null && !onlyPkg.equals(pkg)) continue;
            try {
                if (root.performAction(AccessibilityNodeInfo.ACTION_DISMISS)) {
                    android.util.Log.i(DeviceOwnerGuard.TAG, "lock media: dismissed pip " + pkg);
                }
            } catch (Exception ignored) {
                // The window went away on its own.
            }
        }
    }

    /** The focused application window's root, or the first one; null when none. */
    private AccessibilityNodeInfo frontAppRoot() {
        AccessibilityNodeInfo first = null;
        for (AccessibilityWindowInfo w : visibleWindows()) {
            if (w.getType() != AccessibilityWindowInfo.TYPE_APPLICATION) continue;
            AccessibilityNodeInfo root = w.getRoot();
            if (root == null || root.getPackageName() == null) continue;
            if (w.isFocused()) return root;
            if (first == null) first = root;
        }
        return first;
    }

    /** The host in a browser's address bar, read by the view ids the server lists for it; "" if none. */
    private static String addressBarHost(AccessibilityNodeInfo root, List<String> viewIds) {
        if (root == null || viewIds == null) return "";
        for (String id : viewIds) {
            try {
                List<AccessibilityNodeInfo> found = root.findAccessibilityNodeInfosByViewId(id);
                if (found == null) continue;
                for (AccessibilityNodeInfo node : found) {
                    CharSequence text = node.getText();
                    String host = VideoCallRules.host(text == null ? "" : text.toString());
                    if (!host.isEmpty()) return host;
                }
            } catch (Exception ignored) {
                // A view that went away mid-read: try the next id.
            }
        }
        return "";
    }

    /**
     * One look for a video call (every few seconds, and when a window
     * changes). Closes a listed site while the Video calls switch is on, and
     * takes a frame of a call when one is due. Main thread.
     */
    private void checkVideoCall() {
        try {
            if (!GuardApi.isProtected(this) || GuardApi.isUnlocked(this)) {
                videoCalls.reset();
                return;
            }
            VideoCallRules.Settings settings = GuardApi.videoCalls(this);
            if (!settings.watching()) {
                videoCalls.reset();
                return;
            }
            AccessibilityNodeInfo root = frontAppRoot();
            String front = root == null || root.getPackageName() == null ? "" : root.getPackageName().toString();
            String host = "";
            if (settings.browsers.containsKey(front)) {
                String seen = addressBarHost(root, settings.browsers.get(front));
                if (!seen.isEmpty()) browserHosts.put(front, seen);
                host = browserHosts.containsKey(front) ? browserHosts.get(front) : "";
            }
            // Only the browser in front keeps its remembered page.
            browserHosts.keySet().retainAll(Collections.singleton(front));
            String blocked = VideoCallRules.blockedSite(settings, front, host);
            if (blocked != null) {
                long now = System.currentTimeMillis();
                if (now - lastCoverAt < 700) return;
                lastCoverAt = now;
                browserHosts.remove(front);
                performGlobalAction(GLOBAL_ACTION_HOME);
                // Home is asynchronous: started at once, the cover was put up and
                // then buried by the launcher about 100 ms later, so the child saw
                // only the home screen (seen on the emulator, 2026-11-17).
                final String site = blocked;
                final String browser = front;
                main.postDelayed(() -> startCover(GuardScreenActivity.MODE_VIDEO_CALL, browser, site), COVER_AFTER_HOME_MS);
                return;
            }
            VideoCallRules.Call due = videoCalls.observe(settings,
                    VideoCallRules.source(settings, front, host), inCall(), System.currentTimeMillis());
            if (due != null) captureFrame(due);
        } catch (Exception ignored) {
            // Looked at again in a few seconds.
        }
    }

    /**
     * One screenshot of a call: downscaled to a JPEG in memory, sent to the
     * scanner, and dropped. Never written to disk. A frame counts toward the
     * call's cap whether or not it could be sent, and every outcome is noted
     * for the parents' Devices section (a check that cannot work says so).
     */
    private void captureFrame(VideoCallRules.Call call) {
        videoCalls.taken(call, System.currentTimeMillis());
        final int index = call.frames - 1;
        final String label = UnifiedPushDistributor.label(this, call.source.pkg);
        final Context app = getApplicationContext();
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) {
            GuardApi.setVideoCaptureState(app, "android_too_old");
            return;
        }
        try {
            takeScreenshot(Display.DEFAULT_DISPLAY, frameSender, new TakeScreenshotCallback() {
                @Override
                public void onSuccess(ScreenshotResult result) {
                    String b64 = null;
                    boolean blank = false;
                    HardwareBuffer buffer = result.getHardwareBuffer();
                    try {
                        Bitmap hardware = Bitmap.wrapHardwareBuffer(buffer, result.getColorSpace());
                        Bitmap frame = hardware == null ? null : hardware.copy(Bitmap.Config.ARGB_8888, false);
                        if (hardware != null) hardware.recycle();
                        if (frame != null) {
                            blank = VideoCallRules.looksBlank(samples(frame));
                            if (blank) {
                                frame.recycle();
                            } else {
                                b64 = PhotoScan.encode(frame);
                            }
                        }
                    } catch (Exception | OutOfMemoryError e) {
                        b64 = null;
                    } finally {
                        buffer.close();
                    }
                    if (blank) {
                        // The app keeps its window out of screenshots: nothing to check, and the parents are told.
                        GuardApi.setVideoCaptureState(app, "blank_screen");
                        return;
                    }
                    if (b64 == null) {
                        GuardApi.setVideoCaptureState(app, "encode_failed");
                        return;
                    }
                    int status = GuardApi.uploadVideoCallFrame(app, b64, call, label, index);
                    GuardApi.setVideoCaptureState(app, status >= 200 && status < 300 ? "ok" : "upload_failed_" + status);
                }

                @Override
                public void onFailure(int errorCode) {
                    GuardApi.setVideoCaptureState(app, "screenshot_failed_" + errorCode);
                }
            });
        } catch (Exception e) {
            GuardApi.setVideoCaptureState(app, "screenshot_unavailable");
        }
    }

    /** A 6 x 6 grid of pixels, enough to tell a black (secure) screen from a picture. */
    private static int[] samples(Bitmap frame) {
        int w = frame.getWidth();
        int h = frame.getHeight();
        int[] out = new int[36];
        int n = 0;
        for (int y = 0; y < 6; y++) {
            for (int x = 0; x < 6; x++) {
                out[n++] = frame.getPixel(Math.min(w - 1, (x * 2 + 1) * w / 12), Math.min(h - 1, (y * 2 + 1) * h / 12));
            }
        }
        return out;
    }

    /**
     * Keep the full-screen lock overlay in step with the window in front: up
     * while the phone is locked (on a phone that is not a device owner) and the
     * front window is one the lock covers, down otherwise. Runs on the main
     * thread, where the Accessibility window list and the overlay live.
     */
    private void syncLockOverlay() {
        String front = frontAppPackage();
        // Jarvis mode ends when the lock does, or when the child goes home or to
        // another app (not for the system UI, a call, or the keyguard in front).
        if (jarvisAllowedFromLock && (!LockedJarvisRules.lockInForce(GuardApi.isProtected(this),
                GuardApi.isLocked(this), GuardApi.isUnlocked(this))
                || LockedJarvisRules.leftJarvis(front, System.currentTimeMillis() - jarvisAllowedAt,
                        JARVIS_LAUNCH_GRACE_MS))) {
            jarvisAllowedFromLock = false;
        }
        announceJarvisMode(this);
        String effectiveFront = (GuardRules.OWN_PACKAGE.equals(front) && !jarvisAllowedFromLock)
                ? "com.jarvisos.app.locked"
                : front;
        boolean wanted = GuardRules.lockOverlay(DeviceOwnerGuard.isOwner(this), GuardApi.isProtected(this),
                GuardApi.isLocked(this), GuardApi.isUnlocked(this), effectiveFront, GuardApi.alwaysAllowed(this));
        if (wanted) {
            if (lockOverlay == null) lockOverlay = new GuardOverlay(this);
            lockOverlay.show();
        } else if (lockOverlay != null) {
            lockOverlay.hide();
        }
    }

    /**
     * The package of the topmost application window - not the guard's own
     * overlay, which is an accessibility window, so the lock does not flicker on
     * itself. Empty when nothing is in front.
     */
    private String frontAppPackage() {
        String first = "";
        for (AccessibilityWindowInfo w : visibleWindows()) {
            if (w.getType() != AccessibilityWindowInfo.TYPE_APPLICATION) continue;
            AccessibilityNodeInfo root = w.getRoot();
            if (root == null || root.getPackageName() == null) continue;
            if (w.isFocused()) return root.getPackageName().toString();
            if (first.isEmpty()) first = root.getPackageName().toString();
        }
        return first;
    }

    /**
     * Android's "Allow ... to ...?" dialog for a kind of permission a parent
     * approves first: dismissed (which denies it) and the parents are asked.
     */
    private boolean holdPermission(String pkg, String cls, String text) {
        if (!PermissionGate.isGrantDialog(pkg, cls)) return false;
        if (!GuardApi.isProtected(this) || GuardApi.isUnlocked(this)) return false;
        String group = PermissionGate.group(text);
        String app = lastApp;
        Map<String, String> approvals = GuardApi.permissionApprovals(this);
        if (!PermissionGate.holds(GuardApi.permissionGating(this), approvals, app, group)) return false;
        performGlobalAction(GLOBAL_ACTION_BACK);
        String label = UnifiedPushDistributor.label(this, app);
        if (!approvals.containsKey(PermissionGate.target(app, group))) {
            new Thread(() -> GuardApi.askParent(this, "permission", PermissionGate.target(app, group), label)).start();
        }
        startActivity(new Intent(this, GuardScreenActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP)
                .putExtra(GuardScreenActivity.EXTRA_MODE, GuardScreenActivity.MODE_PERMISSION)
                .putExtra(GuardScreenActivity.EXTRA_APP, label)
                .putExtra(GuardScreenActivity.EXTRA_DENIED,
                        InstallApprovals.DENIED.equals(approvals.get(PermissionGate.target(app, group)))));
        return true;
    }

    /** Which apps wait for a parent's OK; the parents are asked about each new one once. */
    private void checkInstalls() {
        try {
            if (!GuardApi.isProtected(this)) {
                awaitingApproval = Collections.emptySet();
                return;
            }
            Set<String> installed = GuardNotices.userApps(this);
            Set<String> baseline = GuardApi.installBaseline(this, installed);
            Map<String, String> approvals = GuardApi.appApprovals(this);
            Set<String> waiting = InstallApprovals.awaiting(
                    GuardApi.installApprovalRequired(this), installed, baseline, approvals, GuardApi.installApps(this));
            awaitingApproval = waiting;
            for (String pkg : InstallApprovals.toAsk(waiting, approvals)) {
                // The profile goes with the question: a parent deciding about an app
                // should see its version, where it came from and what it can reach.
                GuardApi.askParent(this, "app", pkg, UnifiedPushDistributor.label(this, pkg), null,
                        AppInventory.profile(this, pkg));
            }
        } catch (Exception ignored) {
            // Tried again at the next refresh.
        }
    }

    /**
     * Ways around the web filter (FilterBypass): which installed apps get
     * around it, whether Private DNS or another VPN does, the parents told once
     * about each, and Android's VPN prompt put back when the filter's consent
     * was withdrawn.
     */
    private void checkFilterBypass() {
        try {
            boolean prot = GuardApi.isProtected(this);
            boolean wanted = GuardApi.webFilterWanted(this);
            boolean unlocked = GuardApi.isUnlocked(this);
            Set<String> apps = prot
                    ? FilterBypass.apps(GuardNotices.userApps(this), GuardNotices.vpnApps(this))
                    : Collections.<String>emptySet();
            bypassApps = apps;
            boolean allowed = VpnService.prepare(this) == null;
            boolean running = WebFilterService.active;
            Set<String> now = FilterBypass.conditions(prot, wanted, unlocked, running, allowed,
                    !running && GuardNotices.otherVpnUp(this), GuardNotices.privateDnsHost(this), apps);
            Set<String> reported = GuardApi.bypassReported(this);
            for (String c : FilterBypass.toReport(now, reported)) {
                String event = FilterBypass.event(c);
                String detail = FilterBypass.detail(c);
                if (FilterBypass.BYPASS_APP.equals(event)) detail = UnifiedPushDistributor.label(this, detail);
                GuardApi.reportTamper(this, event, detail);
            }
            GuardApi.setBypassReported(this, now);
            long t = System.currentTimeMillis();
            if (FilterBypass.shouldPrompt(prot, wanted, unlocked, allowed, t, GuardApi.lastFilterPrompt(this))) {
                Intent consent = VpnService.prepare(this);
                if (consent != null) {
                    GuardApi.setLastFilterPrompt(this, t);
                    startActivity(consent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                }
            }
        } catch (Exception ignored) {
            // Tried again at the next refresh.
        }
    }

    /**
     * Safe mode runs no downloaded app, so the guard cannot stop it; it can
     * notice afterwards. Android counts phone starts: a gap since the guard's
     * last run means starts without it, reported to the parents now.
     */
    private void checkBoots() {
        try {
            int boot = Settings.Global.getInt(getContentResolver(), Settings.Global.BOOT_COUNT, 0);
            if (boot <= 0) return;
            int missed = GuardRules.bootsWithoutGuard(GuardApi.lastGuardBoot(this), boot);
            if (missed > 0 && GuardApi.isProtected(this)) {
                GuardApi.reportTamper(this, "boot_without_guard", missed == 1 ? "1 start" : missed + " starts");
            }
            GuardApi.setLastGuardBoot(this, boot);
        } catch (Exception ignored) {
            // No boot counter on this phone: nothing to compare.
        }
    }

    /**
     * A second user or guest has no Jarvis and no guard, so it is a way out.
     * UserManager counts the users on the phone and says whether this one is the
     * system user; a protected phone should have only that one. Reported once
     * per guard run, through the same tamper path as everything else.
     */
    private void checkMultiUser() {
        try {
            if (!GuardApi.isProtected(this) || GuardApi.isUnlocked(this)) return;
            UserManager um = (UserManager) getSystemService(Context.USER_SERVICE);
            if (um == null) return;
            if (um.getUserCount() > 1 || !um.isSystemUser()) {
                if (!multiUserReported) {
                    multiUserReported = true;
                    GuardApi.reportTamper(this, "multi_user");
                }
            }
        } catch (Exception ignored) {
            // No user manager on this phone: nothing to compare.
        }
    }

    /**
     * Warnings before bedtime, school, chores first or the end of the day's
     * time: a dialog with "Ask for more time" ten and five minutes before, and
     * a last heads-up notice a minute before; an app's own last minute too.
     */
    private void checkWarning() {
        boolean active = GuardApi.isProtected(this) && !GuardApi.isLocked(this) && !GuardApi.isUnlocked(this);
        if (!active) {
            // The lock landed (or a parent lifted it): the warning has nothing left to say.
            if (timePanel != null) timePanel.hide();
            return;
        }
        LockWarning.Warning w = warnings.next(System.currentTimeMillis(),
                GuardApi.nextLockAt(this), GuardApi.nextLockReason(this), DeviceNoun.of(this));
        if (w == null && !lastApp.isEmpty()) {
            w = LockWarning.appDue(lastApp, UnifiedPushDistributor.label(this, lastApp),
                    GuardApi.appMinutesLeft(this).get(lastApp), GuardApi.statusDay(this));
            if (w != null && !warnings.markShown(w.key)) w = null;
        }
        if (w == null) return;
        GuardNotices.warn(this, w.title, w.text);
        if (w.dialog()) {
            if (timePanel == null) timePanel = new TimePanelOverlay(this);
            timePanel.show(w.title, w.text);
        } else {
            Toast.makeText(this, w.text, Toast.LENGTH_LONG).show();
        }
    }

    private boolean isAnApp(String pkg, String launcher) {
        return pkg != null && !pkg.isEmpty() && !pkg.equals(launcher)
                && !GuardRules.NEVER_LOCKED.contains(pkg)
                && !GuardRules.SETTINGS.contains(pkg)
                && !PermissionGate.CONTROLLERS.contains(pkg);
    }

    /** Run the web filter while the parents want it (once Android's VPN consent was given). */
    private void syncWebFilter() {
        try {
            boolean wanted = GuardApi.isProtected(this) && GuardApi.webFilterWanted(this);
            if (wanted && !WebFilterService.active && VpnService.prepare(this) == null) {
                startService(new Intent(this, WebFilterService.class));
            } else if (!wanted && WebFilterService.active) {
                startService(new Intent(this, WebFilterService.class).setAction(WebFilterService.ACTION_STOP));
            }
        } catch (Exception ignored) {
            // Tried again at the next refresh.
        }
    }

    private List<AccessibilityWindowInfo> visibleWindows() {
        try {
            List<AccessibilityWindowInfo> w = getWindows();
            return w == null ? Collections.<AccessibilityWindowInfo>emptyList() : w;
        } catch (Exception e) {
            return Collections.emptyList();
        }
    }

    /** App windows sharing the screen (two or more: split screen); a picture-in-picture window floats and does not count. */
    private static int appWindows(List<AccessibilityWindowInfo> windows) {
        int n = 0;
        for (AccessibilityWindowInfo w : windows) {
            if (w.getType() != AccessibilityWindowInfo.TYPE_APPLICATION) continue;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && w.isInPictureInPictureMode()) continue;
            n++;
        }
        return n;
    }

    /** Visible text of a window, depth-limited: enough to see "Jarvis OS" on a Settings page. */
    private static void collectText(AccessibilityNodeInfo node, StringBuilder out, int depth) {
        if (node == null || depth > 12 || out.length() > 4000) return;
        CharSequence t = node.getText();
        if (t != null) out.append(t).append(' ');
        CharSequence d = node.getContentDescription();
        if (d != null) out.append(d).append(' ');
        for (int i = 0; i < node.getChildCount(); i++) collectText(node.getChild(i), out, depth + 1);
    }

    private String launcherPackage() {
        Intent home = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME);
        ResolveInfo info = getPackageManager().resolveActivity(home, PackageManager.MATCH_DEFAULT_ONLY);
        return info != null && info.activityInfo != null ? info.activityInfo.packageName : "";
    }

    @Override
    public void onInterrupt() {
        // Nothing to interrupt: the guard reacts to window changes only.
    }

    @Override
    public boolean onUnbind(Intent intent) {
        // Switched off in Settings (or killed): take the lock down and tell the
        // parents on a child's phone.
        if (lockOverlay != null) lockOverlay.hide();
        if (timePanel != null) timePanel.hide();
        if (GuardApi.isProtected(this) && !GuardApi.isUnlocked(this)) {
            GuardApi.reportTamper(this, "guard_disabled");
        }
        if (installs != null) {
            try {
                unregisterReceiver(installs);
            } catch (Exception ignored) {
                // never registered
            }
        }
        if (wakes != null) {
            try {
                unregisterReceiver(wakes);
            } catch (Exception ignored) {
                // never registered
            }
        }
        if (networkBack != null) {
            try {
                ((ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE)).unregisterNetworkCallback(networkBack);
            } catch (Exception ignored) {
                // never registered
            }
        }
        releaseLockMediaFocus();
        if (refresher != null) refresher.shutdownNow();
        if (frameSender != null) frameSender.shutdownNow();
        if (cameraWatch != null) {
            try {
                ((CameraManager) getSystemService(Context.CAMERA_SERVICE)).unregisterAvailabilityCallback(cameraWatch);
            } catch (Exception ignored) {
                // Already gone.
            }
        }
        videoCalls.reset();
        if (instance == this) instance = null;
        return super.onUnbind(intent);
    }
}
