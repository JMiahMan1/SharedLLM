package com.jarvisos.app;

import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.util.Log;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * Mirrors Capacitor Preferences credentials into a dedicated SharedPreferences
 * file that AppWidgets / WorkManager / BroadcastReceivers can read without
 * starting the WebView. Also stores last-known location for geofence checks.
 */
@CapacitorPlugin(name = "TokenBridge")
public class TokenBridgePlugin extends Plugin {

    private static final String TAG = "TokenBridge";

    public static final String PREFS = "jarvis_widget";
    public static final String KEY_API_KEY = "jarvis_api_key";
    public static final String KEY_SERVER_URL = "jarvis_server_url";
    /**
     * Who this device is. Mirrored here so LocationTrackingService can attribute
     * an upload after the WebView is gone -- without it, background location
     * could authenticate but not say whose position it was.
     */
    public static final String KEY_USERNAME = "jarvis_username";
    public static final String KEY_USER_ID = "jarvis_user_id";
    /**
     * This phone's registration key (the one identity knows it by), mirrored here
     * so the screen guard can name itself on its check-in and be handed the
     * notices queued for it -- an ordinary push cannot address one device. It is
     * not {@link #KEY_DEVICE_ID}, which is only this install's push-stream id.
     */
    public static final String KEY_DEVICE_KEY = "jarvis_device_key";
    public static final String KEY_LAST_LAT = "last_lat";
    public static final String KEY_LAST_LNG = "last_lng";
    public static final String KEY_LAST_TS = "last_ts";
    public static final String KEY_HOME_LAT = "home_lat";
    public static final String KEY_HOME_LNG = "home_lng";
    /** This install's id for the push stream; kept through sign-outs (PushGateway). */
    public static final String KEY_DEVICE_ID = "push_device_id";
    /** The last ntfy message id read from the push stream (PushService). */
    public static final String KEY_PUSH_SINCE = "push_since";
    /** The outbox long poll's cursor while the push stream is unavailable (PushFallback). */
    public static final String KEY_POLL_CURSOR = "push_poll_cursor";
    /** Mirrored Jarvis site theme tokens so native views (GuardScreenView) match the user's theme. */
    public static final String KEY_THEME_ID = "jarvis_theme_id";
    public static final String KEY_THEME_BG = "jarvis_theme_bg";
    public static final String KEY_THEME_SURFACE = "jarvis_theme_surface";
    public static final String KEY_THEME_TEXT = "jarvis_theme_text";
    public static final String KEY_THEME_TEXT_MUTED = "jarvis_theme_text_muted";
    public static final String KEY_THEME_BORDER = "jarvis_theme_border";
    public static final String KEY_THEME_ACCENT = "jarvis_theme_accent";
    public static final String KEY_THEME_ON_ACCENT = "jarvis_theme_on_accent";
    public static final String KEY_THEME_ACCENT_ALT = "jarvis_theme_accent_alt";
    public static final String KEY_THEME_SCHEME = "jarvis_theme_scheme";
    /** The active theme's full token set (JSON), so native surfaces use every token. */
    public static final String KEY_THEME_TOKENS = "jarvis_theme_tokens";


    public static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    @PluginMethod
    public void setCredentials(PluginCall call) {
        String apiKey = call.getString("apiKey");
        String serverUrl = call.getString("serverUrl");
        SharedPreferences p = prefs(getContext());
        String previousKey = p.getString(KEY_API_KEY, null);
        String previousServer = p.getString(KEY_SERVER_URL, null);
        SharedPreferences.Editor ed = p.edit();
        // Clients use their own API key only; drop any internal secret an
        // older build stored here.
        ed.remove("internal_secret");
        if (apiKey != null) {
            if (apiKey.isEmpty()) {
                ed.remove(KEY_API_KEY);
            } else {
                ed.putString(KEY_API_KEY, apiKey);
            }
        }
        boolean accountChanged = apiKey != null && !apiKey.isEmpty()
                && previousKey != null && !previousKey.isEmpty() && !apiKey.equals(previousKey);
        boolean serverChanged = serverUrl != null && !serverUrl.isEmpty() && !serverUrl.equals(previousServer);
        if ((apiKey != null && !apiKey.equals(previousKey)) || serverChanged) {
            // Another person's (or server's) stream starts from now, not from this one's place.
            ed.remove(KEY_PUSH_SINCE);
            ed.remove(KEY_POLL_CURSOR);
        }
        if (serverUrl != null) {
            if (serverUrl.isEmpty()) {
                ed.remove(KEY_SERVER_URL);
            } else {
                ed.putString(KEY_SERVER_URL, serverUrl);
            }
        }
        ed.apply();
        if (apiKey != null) {
            // Signing in starts notifications; signing out ends them and tells
            // apps using Jarvis for UnifiedPush that their endpoints are gone.
            if (apiKey.isEmpty()) {
                PushService.stop(getContext());
                // Signing out has to stop the services that keep reporting, not
                // just the push stream: they read this same key, so leaving them
                // running kept uploading the previous person's location and
                // steps, with their notifications still on screen.
                stopBackgroundServices(getContext());
                // The previous person's local timers, queued callbacks and
                // armed alarms must not ring for the next account.
                LocalTimerStore.clear(getContext());
                // The previous person's notices leave the shade with them.
                PushNotifier.clearAll(getContext());
                UnifiedPushDistributor.signOut(getContext(), previousServer, previousKey);
            } else {
                if (accountChanged) {
                    // The previous person's notices go, so none of their
                    // buttons can act as the new one.
                    LocalTimerStore.clear(getContext());
                    PushNotifier.clearAll(getContext());
                    UnifiedPushDistributor.switchAccount(getContext(), previousServer, previousKey);
                }
                PushService.start(getContext());
                // Signing in (again) puts the collecting workers back: a
                // sign-out cancelled them, and they used to come back only
                // when the activity was created from scratch.
                if (BackgroundWork.ensureScheduled(getContext())) {
                    DeviceHealth.reportSoon(getContext());
                }
            }
        }
        if ((accountChanged || serverChanged) && p.getString(KEY_API_KEY, null) != null) {
            // A running stream re-reads the credentials only when it reconnects.
            PushService.reconnect(getContext());
        }
        call.resolve();
    }

    /**
     * Stop the location and step foreground services and clear their switches.
     *
     * They are started from the WebView, but a sign-out happens here, in native
     * code, after the page that would have stopped them is gone.
     */
    private static void stopBackgroundServices(Context context) {
        LocationTrackingService.setEnabled(context, false);
        StepSyncService.setEnabled(context, false);
        StepSyncService.setStepsEnabled(context, false);
        UsageSyncWorker.cancel(context);
        CommsSyncWorker.cancel(context);
        PhotoScanWorker.cancel(context);
        PhotoBackupWorker.cancel(context);
        // Nearby & offline is per person: back to the defaults, engine stopped.
        try {
            NearbyParts.reset(context);
        } catch (Exception e) {
            Log.w(TAG, "Could not reset Nearby & offline", e);
        }
        Intent stopLocation = new Intent(context, LocationTrackingService.class);
        stopLocation.setAction("stop");
        Intent stopSteps = new Intent(context, StepSyncService.class);
        stopSteps.setAction("stop");
        try {
            context.startService(stopLocation);
            context.startService(stopSteps);
        } catch (Exception e) {
            Log.w(TAG, "Could not stop the background services", e);
        }
    }

    @PluginMethod
    public void setIdentity(PluginCall call) {
        String username = call.getString("username");
        String userId = call.getString("userId");
        SharedPreferences.Editor ed = prefs(getContext()).edit();
        if (username != null) {
            if (username.isEmpty()) {
                ed.remove(KEY_USERNAME);
            } else {
                ed.putString(KEY_USERNAME, username);
            }
        }
        if (userId != null) {
            if (userId.isEmpty()) {
                ed.remove(KEY_USER_ID);
            } else {
                ed.putString(KEY_USER_ID, userId);
            }
        }
        ed.apply();
        call.resolve();
    }

    /**
     * Mirror this phone's registration key for the screen guard, so its check-in
     * can be answered with the notices queued for this device alone. An empty
     * string forgets it (the guard then simply names no device).
     */
    @PluginMethod
    public void setDeviceKey(PluginCall call) {
        String deviceKey = call.getString("deviceKey");
        SharedPreferences.Editor ed = prefs(getContext()).edit();
        if (deviceKey != null) {
            if (deviceKey.isEmpty()) {
                ed.remove(KEY_DEVICE_KEY);
            } else {
                ed.putString(KEY_DEVICE_KEY, deviceKey);
            }
        }
        ed.apply();
        call.resolve();
    }

    @PluginMethod
    public void getCredentials(PluginCall call) {
        JSObject ret = new JSObject();
        SharedPreferences p = prefs(getContext());
        ret.put("apiKey", p.getString(KEY_API_KEY, null));
        ret.put("serverUrl", p.getString(KEY_SERVER_URL, null));
        call.resolve(ret);
    }

    /**
     * This install's id and model, so the web layer's location uploads name the
     * same device as the background service's (one phone, not two).
     */
    @PluginMethod
    public void getDeviceId(PluginCall call) {
        com.getcapacitor.JSObject out = new com.getcapacitor.JSObject();
        out.put("deviceId", PushGateway.deviceId(getContext()));
        out.put("deviceName", LocationTrackingService.deviceName());
        call.resolve(out);
    }

    @PluginMethod
    public void setLastLocation(PluginCall call) {
        Double lat = call.getDouble("latitude");
        Double lng = call.getDouble("longitude");
        if (lat == null || lng == null) {
            call.reject("latitude and longitude required");
            return;
        }
        prefs(getContext()).edit()
            .putFloat(KEY_LAST_LAT, lat.floatValue())
            .putFloat(KEY_LAST_LNG, lng.floatValue())
            .putLong(KEY_LAST_TS, System.currentTimeMillis())
            .apply();
        call.resolve();
    }

    @PluginMethod
    public void setHome(PluginCall call) {
        Double lat = call.getDouble("latitude");
        Double lng = call.getDouble("longitude");
        if (lat == null || lng == null) {
            call.reject("latitude and longitude required");
            return;
        }
        prefs(getContext()).edit()
            .putFloat(KEY_HOME_LAT, lat.floatValue())
            .putFloat(KEY_HOME_LNG, lng.floatValue())
            .apply();
        call.resolve();
    }

    @PluginMethod
    public void refreshWidgets(PluginCall call) {
        com.jarvisos.app.widgets.WidgetUpdater.requestAll(getContext());
        call.resolve();
    }

    @PluginMethod
    public void setTheme(PluginCall call) {
        String before = JarvisTheme.resolve(getContext()).signature();
        SharedPreferences.Editor ed = prefs(getContext()).edit();
        putOrRemove(ed, KEY_THEME_ID, call.getString("themeId"));
        putOrRemove(ed, KEY_THEME_BG, call.getString("bg"));
        putOrRemove(ed, KEY_THEME_SURFACE, call.getString("surface"));
        putOrRemove(ed, KEY_THEME_TEXT, call.getString("text"));
        putOrRemove(ed, KEY_THEME_TEXT_MUTED, call.getString("textMuted"));
        putOrRemove(ed, KEY_THEME_BORDER, call.getString("border"));
        putOrRemove(ed, KEY_THEME_ACCENT, call.getString("accent"));
        putOrRemove(ed, KEY_THEME_ON_ACCENT, call.getString("onAccent"));
        putOrRemove(ed, KEY_THEME_ACCENT_ALT, call.getString("accentAlt"));
        putOrRemove(ed, KEY_THEME_SCHEME, call.getString("scheme"));
        putOrRemove(ed, KEY_THEME_TOKENS, call.getString("tokens"));
        ed.commit();
        // The home-screen widgets paint with the same theme: repaint them when it changed.
        if (!before.equals(JarvisTheme.resolve(getContext()).signature())) {
            com.jarvisos.app.widgets.WidgetUpdater.requestAll(getContext());
        }
        call.resolve();
    }

    private static void putOrRemove(SharedPreferences.Editor ed, String key, String val) {
        if (val != null) {
            if (val.isEmpty()) ed.remove(key);
            else ed.putString(key, val);
        }
    }
}
