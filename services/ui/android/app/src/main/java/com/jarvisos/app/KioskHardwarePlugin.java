package com.jarvisos.app;

import android.content.Context;
import android.media.AudioManager;
import android.os.Build;
import android.os.PowerManager;
import android.view.WindowManager;

import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.io.IOException;
import java.io.InputStream;
import java.util.Base64;
import java.util.List;
import java.util.Map;

/**
 * Native bridge for kiosk hardware (Echo Show 8 style): screen wake/keep-on,
 * brightness, media ducking, local alarm ringing, wake-word arbitration, and
 * physical button interception.
 *
 * <p>Implements every method and event declared in {@code services/ui/src/plugins/kioskHardware.ts}.
 * Zero {@code android.*} leaks into the pure rule classes ({@link KioskButtonRules},
 * {@link SendspinDuckingRules}); they are unit-tested on the host.
 */
@CapacitorPlugin(name = "KioskHardware")
public class KioskHardwarePlugin extends Plugin {

    /** Whether physical key interception is active (kiosk mode). */
    private boolean interceptionEnabled;
    /** Shared wake-word arbitration daemon (one UDP 2330 + UDP 28930 socket pair). */
    private WakeArbitrator arbitrator;
    /** Whether our arbitration listener has already been added to the shared daemon. */
    private boolean arbitratorListenerAdded;
    /** Local alarm/timer ringer. */
    private KioskAlarmPlayer alarmPlayer;
    /** Last known local mute state, for MUTE_TOGGLE events. */
    private boolean muted;
    /** BLE scanner controller (native Android only). */
    private KioskBleScanner bleScanner;

    /* ---------------------------------------------------------------- screen */

    @PluginMethod
    public void wakeScreen(PluginCall call) {
        Context ctx = getContext();
        android.app.Activity activity = getActivity();
        android.view.Window window = activity == null ? null : activity.getWindow();

        // Brief wake lock: bright + acquires the screen (API 27+ via the lock
        // flags themselves; the wake lock works on all API levels).
        try {
            PowerManager pm = (PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
            if (pm != null) {
                PowerManager.WakeLock wl = pm.newWakeLock(
                        PowerManager.SCREEN_BRIGHT_WAKE_LOCK | PowerManager.ACQUIRE_CAUSES_WAKEUP,
                        "jarvis:kiosk-wake");
                wl.setReferenceCounted(false);
                wl.acquire(3000);
            }
        } catch (Exception e) {
            logWarn("wake screen wake lock: " + e.getMessage());
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1 && activity != null) {
            // API 27+: the modern, lint-clean API.
            activity.setShowWhenLocked(true);
            activity.setTurnScreenOn(true);
        } else if (window != null) {
            // API < 27: window flags (avoids any NewApi lint fatal below minSdk 28 anyway).
            window.addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED
                    | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON
                    | WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        }
        call.resolve();
    }

    @PluginMethod
    public void setKeepScreenOn(PluginCall call) {
        boolean enabled = call.getBoolean("enabled", false);
        android.app.Activity activity = getActivity();
        android.view.Window window = activity == null ? null : activity.getWindow();
        if (window == null) {
            call.reject("no window");
            return;
        }
        int flags = window.getAttributes().flags;
        if (enabled) {
            flags |= WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON;
        } else {
            flags &= ~WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON;
        }
        window.setFlags(flags, WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        call.resolve();
    }

    @PluginMethod
    public void setBrightness(PluginCall call) {
        double level = call.getDouble("level", -1.0);
        android.app.Activity activity = getActivity();
        android.view.Window window = activity == null ? null : activity.getWindow();
        if (window == null) {
            call.reject("no window");
            return;
        }
        WindowManager.LayoutParams attrs = window.getAttributes();
        if (level < 0) {
            attrs.screenBrightness = WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_NONE;
        } else {
            float f = (float) level;
            if (f < 0.05f) f = 0.05f;
            if (f > 1.0f) f = 1.0f;
            attrs.screenBrightness = f;
        }
        window.setAttributes(attrs);
        call.resolve();
    }

    /* ---------------------------------------------------------------- ducking */

    @PluginMethod
    public void setDucking(PluginCall call) {
        boolean active = call.getBoolean("active", false);
        Double gainObj = call.getDouble("gain", 0.20);
        float gain = gainObj != null ? gainObj.floatValue() : 0.20f;
        MediaPlaybackService.setDucked(active, gain);
        call.resolve();
    }

    /* ---------------------------------------------------------------- ble scanning */

    @PluginMethod
    public void startBleScan(PluginCall call) {
        String mode = call.getString("mode", "low_power");
        Context ctx = getContext();
        if (ctx == null) {
            call.reject("no context");
            return;
        }
        if (bleScanner == null) {
            bleScanner = new KioskBleScanner();
            bleScanner.setBatchListener(items -> {
                JSArray arr = new JSArray();
                for (KioskBleScanner.Item it : items) {
                    JSObject o = new JSObject();
                    o.put("address", it.address);
                    o.put("rssi", it.rssi);
                    if (it.name != null) o.put("name", it.name);
                    JSObject mfg = new JSObject();
                    for (Map.Entry<Integer, String> kv : it.manufacturerData.entrySet()) {
                        mfg.put(String.valueOf(kv.getKey()), kv.getValue());
                    }
                    o.put("manufacturer_data", mfg);
                    JSObject svc = new JSObject();
                    for (Map.Entry<String, String> kv : it.serviceData.entrySet()) {
                        svc.put(kv.getKey(), kv.getValue());
                    }
                    o.put("service_data", svc);
                    JSArray uuids = new JSArray();
                    for (String u : it.serviceUuids) uuids.put(u);
                    o.put("service_uuids", uuids);
                    if (it.txPower != null) o.put("tx_power", it.txPower);
                    arr.put(o);
                }
                JSObject payload = new JSObject();
                payload.put("items", arr);
                notifyListeners("kioskBleBatch", payload);
            });
        }
        bleScanner.start(ctx, mode);
        call.resolve(bleStatus());
    }

    @PluginMethod
    public void stopBleScan(PluginCall call) {
        if (bleScanner != null) bleScanner.stop();
        call.resolve(bleStatus());
    }

    @PluginMethod
    public void getBleScanStatus(PluginCall call) {
        call.resolve(bleStatus());
    }

    /** Public teardown hook called by {@link MainActivity#onDestroy}. */
    public void handleOnDestroy() {
        if (bleScanner != null) {
            bleScanner.destroy();
            bleScanner = null;
        }
    }

    private JSObject bleStatus() {
        JSObject ret = new JSObject();
        ret.put("running", bleScanner != null && bleScanner.isScanning());
        ret.put("supported", true);
        return ret;
    }

    /* ---------------------------------------------------------------- alarm */

    @PluginMethod
    public void startAlarmRing(PluginCall call) {
        String timerId = call.getString("timerId", "");
        String title = call.getString("title", "");
        String kind = call.getString("kind", "alarm");
        if (timerId == null || timerId.isEmpty()) {
            call.reject("timerId required");
            return;
        }
        wakeScreen(call);
        if (alarmPlayer == null) {
            alarmPlayer = new KioskAlarmPlayer(getContext());
        }
        alarmPlayer.start(timerId, title, kind);
        if (arbitrator != null) {
            arbitrator.broadcastRinging(true);
        }
        // A rich alarm carries its ordered content labels (weather, chime, a
        // spoken message...): Execution plays and loops them, the kiosk screen
        // shows them, so the native ring event names them too.
        JSArray labels = call.getArray("labels");
        JSObject event = new JSObject().put("timerId", timerId)
                .put("title", title).put("kind", kind);
        if (labels != null) {
            event.put("labels", labels);
        }
        notifyHardware("alarm_ringing", event);
        call.resolve();
    }

    @PluginMethod
    public void stopAlarmRing(PluginCall call) {
        String timerId = call.getString("timerId", null);
        boolean broadcastStop = call.getBoolean("broadcastStop", false);
        if (alarmPlayer != null) {
            alarmPlayer.stop();
        }
        if (arbitrator != null) {
            arbitrator.broadcastRinging(false);
            if (broadcastStop) {
                int stopId = timerId == null ? 0 : timerId.hashCode();
                arbitrator.broadcastStop(stopId);
            }
        }
        notifyHardware("alarm_stopped", new JSObject().put("timerId", timerId));
        call.resolve();
    }

    /* ---------------------------------------------------------------- arbitration */

    @PluginMethod
    public void configureArbitration(PluginCall call) {
        String node = call.getString("node", "");
        String meshKeyB64 = call.getString("meshKeyB64", null);
        int kioskPort = call.getInt("kioskPort", WakeArbitrationRules.KIOSK_PORT);
        int hmaPort = call.getInt("hmaPort", WakeArbitrationRules.HMA1_PORT);

        // Use the shared arbitration daemon so AssistService and this plugin share
        // ONE UDP 2330 + UDP 28930 socket pair (zero port bind conflicts).
        arbitrator = WakeArbitrator.getInstance(getContext());
        if (!arbitratorListenerAdded) {
            arbitrator.addListener(new WakeArbitrator.Listener() {
                @Override
                public void onPeerDuck(boolean active) {
                    MediaPlaybackService.setDucked(active, 0.20f);
                    notifyHardware("peer_duck", new JSObject().put("active", active));
                }

                @Override
                public void onPeerRing(String peerId, boolean ringing) {
                    notifyHardware("peer_ring", new JSObject().put("peer", peerId)
                            .put("active", ringing));
                    if (ringing && alarmPlayer != null) {
                        // A peer is ringing: keep our own screen awake; the peer's
                        // alarm is the audible one locally unless we start ours.
                    }
                }

                @Override
                public void onPeerStop(String peerId, int stopId) {
                    if (alarmPlayer != null) alarmPlayer.stop();
                    notifyHardware("peer_stop", new JSObject().put("peer", peerId)
                            .put("stopId", stopId));
                }

                @Override
                public void onPeerBeacon(String node, String ip) {
                    // Peer presence; no media action required locally.
                }
            });
            arbitratorListenerAdded = true;
        }

        byte[] netKey = null;
        if (meshKeyB64 != null && !meshKeyB64.isEmpty()) {
            try {
                netKey = Base64.getDecoder().decode(meshKeyB64);
            } catch (IllegalArgumentException e) {
                logWarn("mesh key b64 decode: " + e.getMessage());
            }
        }
        arbitrator.setMeshKey(netKey, node);
        arbitrator.start();
        interceptionEnabled = true;
        call.resolve();
    }

    /** Public getter for {@link #interceptionEnabled} used by {@link MainActivity#dispatchKeyEvent}. */
    public boolean isInterceptionEnabled() {
        return interceptionEnabled;
    }

    /* ---------------------------------------------------------------- state */

    @PluginMethod
    public void getHardwareState(PluginCall call) {
        JSObject ret = new JSObject();
        Context ctx = getContext();
        String sysfs = "/sys/devices/platform/amazon-gating/state";
        String latch = readSysfs(sysfs);
        Boolean mutedLatch = KioskButtonRules.parsePrivacyLatch(latch);
        boolean privacySupported = latch != null;
        muted = mutedLatch != null ? mutedLatch : muted;
        ret.put("muted", muted);
        ret.put("volume", currentVolume());
        ret.put("privacySwitchSupported", privacySupported);
        ret.put("wakeWordModelReady", wakeWordModelReady(ctx));
        call.resolve(ret);
    }

    /* ---------------------------------------------------------------- hardware keys */

    /**
     * Package-private entry point called by {@link MainActivity#dispatchKeyEvent}
     * when kiosk hardware interception is enabled. Feeds physical keys into the
     * button state machine and emits hardware events. Returns the action taken.
     */
    KioskButtonRules.Action onHardwareKey(int keyCode, boolean isDown, int repeatCount, long nowMs) {
        if (!interceptionEnabled) return KioskButtonRules.Action.NONE;
        KioskButtonRules.Action action = buttonRules.onKey(keyCode, isDown, repeatCount, nowMs);
        switch (action) {
            case VOLUME_UP:
            case VOLUME_DOWN: {
                adjustVolume(action == KioskButtonRules.Action.VOLUME_UP);
                notifyHardware("volume_change", new JSObject().put("volume", currentVolume()));
                break;
            }
            case ACTION_PRESS:
            case PAIR_COMBO:
                notifyHardware("action_press", new JSObject());
                break;
            case MUTE_TOGGLE:
                muted = !muted;
                notifyHardware("mute_change", new JSObject().put("muted", muted));
                break;
            case NONE:
            default:
                break;
        }
        return action;
    }

    /* ---------------------------------------------------------------- internals */

    /** Button rules state machine (pure Java, no android.*). */
    private final KioskButtonRules buttonRules = new KioskButtonRules();

    private void adjustVolume(boolean up) {
        Context ctx = getContext();
        AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        if (am == null) return;
        am.adjustStreamVolume(AudioManager.STREAM_MUSIC,
                up ? AudioManager.ADJUST_RAISE : AudioManager.ADJUST_LOWER, 0);
    }

    private float currentVolume() {
        Context ctx = getContext();
        AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        if (am == null) return 0.5f;
        int vol = am.getStreamVolume(AudioManager.STREAM_MUSIC);
        int max = am.getStreamMaxVolume(AudioManager.STREAM_MUSIC);
        return max > 0 ? vol / (float) max : 0.5f;
    }

    private boolean wakeWordModelReady(Context ctx) {
        try (InputStream is = ctx.getAssets().open("wake/hey_jarvis.tflite")) {
            return is != null;
        } catch (IOException e) {
            return false;
        }
    }

    private String readSysfs(String path) {
        File file = new File(path);
        if (!file.exists() || !file.canRead()) return null;
        StringBuilder sb = new StringBuilder();
        BufferedReader reader = null;
        try {
            reader = new BufferedReader(new FileReader(file));
            String line = reader.readLine();
            if (line != null) sb.append(line.trim());
        } catch (IOException e) {
            return null;
        } finally {
            if (reader != null) try { reader.close(); } catch (IOException ignored) {}
        }
        return sb.length() == 0 ? null : sb.toString();
    }

    private void notifyHardware(String type, JSObject data) {
        try {
            if (data != null) data.put("type", type);
            JSObject event = data == null ? new JSObject().put("type", type) : data;
            notifyListeners("hardware", event);
        } catch (Exception e) {
            logWarn("notify hardware: " + e.getMessage());
        }
    }

    private void logWarn(String msg) {
        android.util.Log.w("KioskHardware", msg);
    }
}
