package com.jarvisos.app;

import android.app.ActivityManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.media.AudioAttributes;
import android.media.AudioDeviceCallback;
import android.media.AudioDeviceInfo;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.MediaMetadata;
import android.media.session.MediaController;
import android.media.session.MediaSessionManager;
import android.media.session.PlaybackState;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.TextUtils;
import android.util.Log;

import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import java.util.List;

/**
 * What other apps are playing right now (YouTube, Spotify, podcasts, browser
 * media). Backed by the system's media sessions, which Android only exposes to
 * an app that has been granted Notification access. We never prompt for it; the
 * person flips the toggle in Settings, exactly like Usage access.
 *
 * <p>It also owns the phone player's Android audio route: the outputs present,
 * which one media goes to, media audio focus, and repairing the leftovers of a
 * call or a Bluetooth sink that slept through a pause. The web player cannot
 * see any of that from a WebView, so it asks here and gets an
 * {@code audioRouteChanged} / {@code audioFocusChanged} event back.
 */
@CapacitorPlugin(name = "MediaSession")
public class MediaSessionPlugin extends Plugin {

    private static final String TAG = "PhoneAudio";
    /** Route changes arrive in bursts (A2DP suspends and reconnects); tell the web player once. */
    private static final long ROUTE_NOTIFY_DELAY_MS = 500L;

    private final Handler main = new Handler(Looper.getMainLooper());
    private AudioDeviceCallback deviceCallback;
    private boolean routeNotifyScheduled;

    private AudioFocusRequest mediaFocus;
    private boolean mediaFocusHeld;
    private final AudioManager.OnAudioFocusChangeListener mediaFocusListener = change -> {
        String event = PhoneAudioRules.focusEvent(change);
        if (change == AudioManager.AUDIOFOCUS_LOSS
                || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT
                || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK) {
            mediaFocusHeld = false;
        }
        emitFocus(event);
    };

    @Override
    public void load() {
        AudioManager audio = audioManager();
        if (audio == null) return;
        deviceCallback = new AudioDeviceCallback() {
            @Override
            public void onAudioDevicesAdded(AudioDeviceInfo[] addedDevices) {
                scheduleRouteNotify();
            }

            @Override
            public void onAudioDevicesRemoved(AudioDeviceInfo[] removedDevices) {
                scheduleRouteNotify();
            }
        };
        try {
            audio.registerAudioDeviceCallback(deviceCallback, main);
        } catch (Exception e) {
            Log.w(TAG, "could not watch the audio route: " + e.getMessage());
        }
    }

    @Override
    protected void handleOnDestroy() {
        releaseMediaFocus();
        AudioManager audio = audioManager();
        if (audio != null && deviceCallback != null) {
            try {
                audio.unregisterAudioDeviceCallback(deviceCallback);
            } catch (Exception e) {
                // Already gone.
            }
        }
        deviceCallback = null;
        super.handleOnDestroy();
    }

    @PluginMethod
    public void hasAccess(PluginCall call) {
        JSObject ret = new JSObject();
        ret.put("granted", hasNotificationAccess());
        call.resolve(ret);
    }

    @PluginMethod
    public void openSettings(PluginCall call) {
        Intent intent = new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS);
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        bridge.getContext().startActivity(intent);
        call.resolve();
    }

    /**
     * Whether this APK reports what other apps play by itself
     * ({@link MediaSessionListenerService}); the WebView then stops doing it,
     * so nothing is reported twice. An older APK has no such method.
     */
    @PluginMethod
    public void nativeReports(PluginCall call) {
        JSObject ret = new JSObject();
        ret.put("media", true);
        call.resolve(ret);
    }

    @PluginMethod
    public void getActive(PluginCall call) {
        JSArray sessions = new JSArray();
        if (hasNotificationAccess()) {
            MediaSessionManager manager =
                    (MediaSessionManager) bridge.getContext().getSystemService(Context.MEDIA_SESSION_SERVICE);
            ComponentName listener =
                    new ComponentName(bridge.getContext(), MediaSessionListenerService.class);
            try {
                List<MediaController> controllers = manager.getActiveSessions(listener);
                if (controllers != null) {
                    for (MediaController controller : controllers) {
                        JSObject session = readSession(controller);
                        if (session != null) {
                            sessions.put(session);
                        }
                    }
                }
            } catch (Exception e) {
                // Access can be revoked between the check and the read; treat as empty.
            }
        }
        JSObject ret = new JSObject();
        ret.put("sessions", sessions);
        call.resolve(ret);
    }

    private boolean hasNotificationAccess() {
        try {
            String enabled = Settings.Secure.getString(
                    bridge.getContext().getContentResolver(),
                    "enabled_notification_listeners");
            if (TextUtils.isEmpty(enabled)) {
                return false;
            }
            ComponentName listener =
                    new ComponentName(bridge.getContext(), MediaSessionListenerService.class);
            return enabled.contains(listener.flattenToString());
        } catch (Exception e) {
            return false;
        }
    }

    // --- the phone's own audio route and focus -----------------------------

    private AudioManager audioManager() {
        try {
            return (AudioManager) bridge.getContext().getSystemService(Context.AUDIO_SERVICE);
        } catch (Exception e) {
            return null;
        }
    }

    /** Where media is going now: Android's mode, communication device and outputs. */
    @PluginMethod
    public void getAudioRoute(PluginCall call) {
        call.resolve(routeSnapshot());
    }

    /** Open Android's own output switcher, where the person picks the real route. */
    @PluginMethod
    public void openOutputSwitcher(PluginCall call) {
        Intent intent;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            // Not exposed as a Settings.Panel constant in every SDK, but stable
            // since Android 11: the system's own media output panel.
            intent = new Intent("android.settings.panel.action.MEDIA_OUTPUT");
        } else {
            intent = new Intent(Settings.ACTION_BLUETOOTH_SETTINGS);
        }
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        try {
            bridge.getContext().startActivity(intent);
        } catch (Exception first) {
            try {
                Intent fallback = new Intent(Settings.ACTION_SOUND_SETTINGS);
                fallback.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                bridge.getContext().startActivity(fallback);
            } catch (Exception second) {
                Log.w(TAG, "could not open the output switcher: " + second.getMessage());
            }
        }
        call.resolve();
    }

    /** Ask for media focus before the web player starts or resumes. */
    @PluginMethod
    public void requestMediaFocus(PluginCall call) {
        AssistService.noteMediaActive();
        AudioManager audio = audioManager();
        boolean granted = false;
        if (audio != null) {
            try {
                AudioAttributes attributes = new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                        .build();
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    if (mediaFocus == null) {
                        mediaFocus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                                .setAudioAttributes(attributes)
                                .setOnAudioFocusChangeListener(mediaFocusListener)
                                .setWillPauseWhenDucked(true)
                                .build();
                    }
                    granted = audio.requestAudioFocus(mediaFocus) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
                } else {
                    granted = audio.requestAudioFocus(mediaFocusListener, AudioManager.STREAM_MUSIC,
                            AudioManager.AUDIOFOCUS_GAIN) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
                }
                mediaFocusHeld = granted;
            } catch (Exception e) {
                Log.w(TAG, "could not take media focus: " + e.getMessage());
            }
        }
        JSObject ret = new JSObject();
        ret.put("granted", granted);
        call.resolve(ret);
    }

    /** Give media focus back on pause/stop, so the person's other apps can play. */
    @PluginMethod
    public void releaseMediaFocus(PluginCall call) {
        releaseMediaFocus();
        call.resolve();
    }

    private void releaseMediaFocus() {
        if (!mediaFocusHeld && mediaFocus == null) return;
        AudioManager audio = audioManager();
        if (audio != null) {
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && mediaFocus != null) {
                    audio.abandonAudioFocusRequest(mediaFocus);
                } else {
                    audio.abandonAudioFocus(mediaFocusListener);
                }
            } catch (Exception e) {
                // Focus goes with the process anyway.
            }
        }
        mediaFocusHeld = false;
        mediaFocus = null;
    }

    /**
     * A call or voice session left the phone in communication mode. When
     * neither is running, put it back to normal so media returns to A2DP
     * instead of the earpiece. The web player passes whether one of its calls
     * is live; native capture is checked here.
     */
    @PluginMethod
    public void resetCommunicationMode(PluginCall call) {
        boolean callActive = Boolean.TRUE.equals(call.getBoolean("callActive", false));
        boolean microphoneActive = call.getBoolean("microphoneActive") != null
                ? Boolean.TRUE.equals(call.getBoolean("microphoneActive"))
                : AssistService.isCapturing();
        AudioManager audio = audioManager();
        JSObject ret = new JSObject();
        ret.put("reset", false);
        if (audio == null) {
            call.resolve(ret);
            return;
        }
        int before = AudioManager.MODE_INVALID;
        try {
            before = audio.getMode();
            boolean reset = PhoneAudioRules.shouldResetCommunicationMode(
                    before == AudioManager.MODE_IN_COMMUNICATION, callActive, microphoneActive);
            ret.put("modeBefore", modeName(before));
            ret.put("reset", reset);
            if (reset) {
                audio.setMode(AudioManager.MODE_NORMAL);
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    audio.clearCommunicationDevice();
                } else {
                    audio.stopBluetoothSco();
                    audio.setBluetoothScoOn(false);
                    audio.setSpeakerphoneOn(false);
                }
                scheduleRouteNotify();
            }
            ret.put("mode", modeName(audio.getMode()));
        } catch (Exception e) {
            Log.w(TAG, "could not reset communication mode: " + e.getMessage());
            ret.put("modeBefore", modeName(before));
        }
        call.resolve(ret);
    }

    /** The web player's route/mode/context snapshot, in the app's normal debug log. */
    @PluginMethod
    public void logDiagnostics(PluginCall call) {
        AssistService.noteMediaActive();
        Log.i(TAG, call.getString("detail", "") + " " + AssistService.captureSummary());
        call.resolve();
    }

    private void scheduleRouteNotify() {
        if (routeNotifyScheduled) return;
        routeNotifyScheduled = true;
        main.postDelayed(() -> {
            routeNotifyScheduled = false;
            JSObject route = routeSnapshot();
            try {
                notifyListeners("audioRouteChanged", route);
            } catch (Exception e) {
                // No web listener yet (the app is starting or closing).
            }
        }, ROUTE_NOTIFY_DELAY_MS);
    }

    private void emitFocus(String event) {
        JSObject data = new JSObject();
        data.put("event", event);
        data.put("focusHeld", mediaFocusHeld);
        try {
            notifyListeners("audioFocusChanged", data);
        } catch (Exception e) {
            // No web listener; the next request asks anew.
        }
    }

    private JSObject routeSnapshot() {
        JSObject route = new JSObject();
        AudioManager audio = audioManager();
        if (audio == null) {
            route.put("mode", "unknown");
            route.put("modeRaw", -1);
            route.put("outputs", new JSArray());
            route.put("activeOutput", JSObject.NULL);
            route.put("communicationDevice", JSObject.NULL);
            route.put("a2dpConnected", false);
            route.put("bluetoothName", JSObject.NULL);
            route.put("focusHeld", false);
            route.put("wakeMic", AssistService.captureSummary());
            return route;
        }
        int mode = audio.getMode();
        route.put("mode", modeName(mode));
        route.put("modeRaw", mode);

        AudioDeviceInfo[] devices = new AudioDeviceInfo[0];
        try {
            devices = audio.getDevices(AudioManager.GET_DEVICES_OUTPUTS);
        } catch (Exception e) {
            // Older/odd builds: report no outputs rather than fail.
        }
        JSArray outputs = new JSArray();
        AudioDeviceInfo best = null;
        int bestRank = -1;
        AudioDeviceInfo bestBluetooth = null;
        for (AudioDeviceInfo device : devices) {
            if (device == null || !device.isSink()) continue;
            outputs.put(deviceJson(device));
            int type = device.getType();
            int rank = outputRank(type);
            if (rank > bestRank) {
                bestRank = rank;
                best = device;
            }
            if (isBluetooth(type) && bestBluetooth == null) bestBluetooth = device;
        }
        route.put("outputs", outputs);
        route.put("activeOutput", best == null ? JSObject.NULL : deviceJson(best));
        route.put("a2dpConnected", bestBluetooth != null);
        route.put("bluetoothName", bestBluetooth == null ? JSObject.NULL : productName(bestBluetooth));
        route.put("communicationDevice", communicationDevice(audio, mode));
        try {
            route.put("volume", audio.getStreamVolume(AudioManager.STREAM_MUSIC));
            route.put("maxVolume", audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC));
        } catch (Exception e) {
            route.put("volume", JSObject.NULL);
            route.put("maxVolume", JSObject.NULL);
        }
        route.put("focusHeld", mediaFocusHeld);
        route.put("wakeMic", AssistService.captureSummary());
        return route;
    }

    private JSObject deviceJson(AudioDeviceInfo device) {
        JSObject out = new JSObject();
        out.put("type", outputTypeName(device.getType()));
        out.put("typeRaw", device.getType());
        out.put("name", productName(device));
        return out;
    }

    private String communicationDevice(AudioManager audio, int mode) {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                AudioDeviceInfo device = audio.getCommunicationDevice();
                if (device != null) return productName(device);
            }
            if (audio.isBluetoothScoOn()) return "bluetoothSco";
            if (audio.isSpeakerphoneOn()) return "speaker";
            if (mode == AudioManager.MODE_IN_COMMUNICATION) return "earpiece";
        } catch (Exception e) {
            // Unreadable: callers treat it as unknown.
        }
        return null;
    }

    private static String productName(AudioDeviceInfo device) {
        CharSequence name = null;
        try {
            name = device.getProductName();
        } catch (Exception e) {
            // Some outputs have no usable name.
        }
        return name == null ? "" : name.toString();
    }

    private static boolean isBluetooth(int type) {
        return type == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP
                || type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO
                || type == AudioDeviceInfo.TYPE_BLE_HEADSET
                || type == AudioDeviceInfo.TYPE_BLE_SPEAKER
                || type == AudioDeviceInfo.TYPE_HEARING_AID;
    }

    /** Prefer a connected Bluetooth sink, then wired/USB, then the phone itself. */
    private static int outputRank(int type) {
        if (isBluetooth(type)) return 4;
        switch (type) {
            case AudioDeviceInfo.TYPE_USB_HEADSET:
            case AudioDeviceInfo.TYPE_USB_DEVICE:
            case AudioDeviceInfo.TYPE_WIRED_HEADSET:
            case AudioDeviceInfo.TYPE_WIRED_HEADPHONES:
            case AudioDeviceInfo.TYPE_HDMI:
            case AudioDeviceInfo.TYPE_AUX_LINE:
                return 3;
            case AudioDeviceInfo.TYPE_BUILTIN_SPEAKER:
            case AudioDeviceInfo.TYPE_BUILTIN_SPEAKER_SAFE:
            case AudioDeviceInfo.TYPE_BUILTIN_EARPIECE:
                return 1;
            default:
                return 2;
        }
    }

    private static String modeName(int mode) {
        switch (mode) {
            case AudioManager.MODE_NORMAL:
                return "normal";
            case AudioManager.MODE_RINGTONE:
                return "ringtone";
            case AudioManager.MODE_IN_CALL:
                return "inCall";
            case AudioManager.MODE_IN_COMMUNICATION:
                return "inCommunication";
            case AudioManager.MODE_CALL_SCREENING:
                return "callScreening";
            default:
                return "unknown";
        }
    }

    private static String outputTypeName(int type) {
        switch (type) {
            case AudioDeviceInfo.TYPE_BUILTIN_EARPIECE:
                return "earpiece";
            case AudioDeviceInfo.TYPE_BUILTIN_SPEAKER:
            case AudioDeviceInfo.TYPE_BUILTIN_SPEAKER_SAFE:
                return "speaker";
            case AudioDeviceInfo.TYPE_WIRED_HEADSET:
                return "wiredHeadset";
            case AudioDeviceInfo.TYPE_WIRED_HEADPHONES:
                return "wiredHeadphones";
            case AudioDeviceInfo.TYPE_BLUETOOTH_SCO:
                return "bluetoothSco";
            case AudioDeviceInfo.TYPE_BLUETOOTH_A2DP:
                return "bluetoothA2dp";
            case AudioDeviceInfo.TYPE_BLE_HEADSET:
                return "bleHeadset";
            case AudioDeviceInfo.TYPE_BLE_SPEAKER:
                return "bleSpeaker";
            case AudioDeviceInfo.TYPE_HEARING_AID:
                return "hearingAid";
            case AudioDeviceInfo.TYPE_USB_HEADSET:
                return "usbHeadset";
            case AudioDeviceInfo.TYPE_USB_DEVICE:
                return "usb";
            case AudioDeviceInfo.TYPE_HDMI:
                return "hdmi";
            case AudioDeviceInfo.TYPE_AUX_LINE:
                return "aux";
            default:
                return "other";
        }
    }

    static JSObject readSession(MediaController controller) {
        if (controller == null) {
            return null;
        }
        PlaybackState state = controller.getPlaybackState();
        MediaMetadata meta = controller.getMetadata();
        if (meta == null && state == null) {
            return null;
        }
        JSObject session = new JSObject();
        String pkg = controller.getPackageName();
        session.put("app", pkg == null ? "" : pkg);
        String title = meta != null ? meta.getString(MediaMetadata.METADATA_KEY_TITLE) : null;
        session.put("title", title == null ? "" : title);
        String artist = meta != null ? meta.getString(MediaMetadata.METADATA_KEY_ARTIST) : null;
        if (artist == null && meta != null) {
            artist = meta.getString(MediaMetadata.METADATA_KEY_ALBUM_ARTIST);
        }
        session.put("artist", artist == null ? "" : artist);
        String album = meta != null ? meta.getString(MediaMetadata.METADATA_KEY_ALBUM) : null;
        session.put("album", album == null ? "" : album);
        long duration = meta != null ? meta.getLong(MediaMetadata.METADATA_KEY_DURATION) : 0L;
        session.put("durationMs", Math.max(0L, duration));
        long position = state != null ? state.getPosition() : 0L;
        session.put("positionMs", Math.max(0L, position));
        int playback = state != null ? state.getState() : PlaybackState.STATE_NONE;
        session.put("playing", playback == PlaybackState.STATE_PLAYING);
        // Skip sessions that expose nothing useful.
        if (session.optString("title", "").isEmpty()
                && session.optString("artist", "").isEmpty()) {
            return null;
        }
        return session;
    }
}
