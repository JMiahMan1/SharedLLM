package com.jarvisos.app;
import android.Manifest;

import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.PermissionState;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.PermissionCallback;
import com.getcapacitor.annotation.Permission;

/**
 * The web app's side of a background drop-in ({@link DropInCall}): native
 * says {@code join} (Telecom answered a ring) or {@code hangup} (Hang up on
 * the call notification); the web app says {@code ended} when its call is
 * over so the Telecom call and the foreground service end with it.
 */
@CapacitorPlugin(name = "DropIn", permissions = {
        @Permission(alias = "microphone", strings = {Manifest.permission.RECORD_AUDIO}),
        @Permission(alias = "phone", strings = {Manifest.permission.READ_PHONE_NUMBERS})
})
public class DropInPlugin extends Plugin {
    private static volatile DropInPlugin instance;

    @Override
    public void load() {
        instance = this;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M
                && getActivity() != null
                && DropInCall.enabled(getContext())) {
            boolean missingMic = getPermissionState("microphone") != PermissionState.GRANTED;
            boolean missingPhone = getPermissionState("phone") != PermissionState.GRANTED;
            if (missingMic && missingPhone) {
                getActivity().requestPermissions(
                        new String[]{Manifest.permission.RECORD_AUDIO, Manifest.permission.READ_PHONE_NUMBERS}, 0x0D1D);
            } else if (missingMic) {
                getActivity().requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, 0x0D1D);
            } else if (missingPhone) {
                getActivity().requestPermissions(new String[]{Manifest.permission.READ_PHONE_NUMBERS}, 0x0D1D);
            }
        }
    }

    @Override
    protected void handleOnDestroy() {
        if (instance == this) instance = null;
    }

    /** Whether the app's WebView is running (so a Drop In it holds can still be live). */
    static boolean hasWebView() {
        DropInPlugin plugin = instance;
        return plugin != null && plugin.getBridge() != null;
    }

    /** Ask the running WebView to join {@code room}; false when there is none. */
    static boolean join(String room, String name) {
        DropInPlugin plugin = instance;
        if (plugin == null || plugin.getBridge() == null) return false;
        JSObject data = new JSObject();
        data.put("room", room);
        data.put("name", name);
        plugin.notifyListeners("join", data, true);
        return true;
    }

    static void hangUp() {
        DropInPlugin plugin = instance;
        if (plugin != null) plugin.notifyListeners("hangup", new JSObject(), false);
    }

    /** The web app's call ended (or never started): end the Telecom call. */
    @PluginMethod
    public void ended(PluginCall call) {
        new Handler(Looper.getMainLooper()).post(() -> {
            DropInCall.end(getContext());
            // The call page was allowed over the lock screen for the call only;
            // Jarvis opened from the screen-time lock keeps its own hold, so
            // MainActivity decides what is left (LockedJarvisRules).
            android.app.Activity activity = getActivity();
            if (activity instanceof MainActivity) {
                ((MainActivity) activity).dropInEnded();
            } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1 && activity != null) {
                activity.setShowWhenLocked(false);
                activity.setTurnScreenOn(false);
            }
        });
        call.resolve();
    }

    @PluginMethod
    public void status(PluginCall call) {
        JSObject result = new JSObject();
        result.put("active", DropInCall.isActive());
        result.put("overOtherApps", DropInCall.canOpenOverOtherApps(getContext()));
        result.put("microphone", getPermissionState("microphone") == PermissionState.GRANTED);
        result.put("phone", getPermissionState("phone") == PermissionState.GRANTED);
        call.resolve(result);
    }

    @PluginMethod
    public void requestCallPermissions(PluginCall call) {
        if (getPermissionState("microphone") != PermissionState.GRANTED) {
            requestPermissionForAlias("microphone", call, "microphoneThenPhone");
            return;
        }
        requestPhonePermission(call);
    }

    @PermissionCallback
    private void microphoneThenPhone(PluginCall call) {
        requestPhonePermission(call);
    }

    private void requestPhonePermission(PluginCall call) {
        if (getPermissionState("phone") != PermissionState.GRANTED) {
            requestPermissionForAlias("phone", call, "callPermissionsResult");
            return;
        }
        resolveCallPermissions(call);
    }

    @PermissionCallback
    private void callPermissionsResult(PluginCall call) {
        resolveCallPermissions(call);
    }

    private void resolveCallPermissions(PluginCall call) {
        JSObject result = new JSObject();
        boolean microphone = getPermissionState("microphone") == PermissionState.GRANTED;
        boolean phone = getPermissionState("phone") == PermissionState.GRANTED;
        result.put("granted", microphone);
        result.put("microphone", microphone);
        result.put("phone", phone);
        call.resolve(result);
    }

    /** The web app is in the Drop In call for {@code room}: the native safety net need not ring. */
    @PluginMethod
    public void joined(PluginCall call) {
        DropInCall.markJoined(call.getString("room"));
        call.resolve();
    }

    /** Open Android's "Display over other apps" page for Jarvis (it lets a Drop In open the call at once). */
    @PluginMethod
    public void openOverlaySettings(PluginCall call) {
        try {
            android.content.Intent intent = new android.content.Intent(
                    android.provider.Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                    android.net.Uri.parse("package:" + getContext().getPackageName()))
                    .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
            getContext().startActivity(intent);
            call.resolve();
        } catch (Exception e) {
            call.reject("Could not open the setting: " + e.getMessage());
        }
    }
}
