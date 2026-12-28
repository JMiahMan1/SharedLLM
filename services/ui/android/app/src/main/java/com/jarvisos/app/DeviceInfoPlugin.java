package com.jarvisos.app;

import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.Configuration;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import org.json.JSONObject;

/**
 * What kind of device this is, as Android defines it.
 *
 * {@code Device.getInfo()} from @capacitor/device reports the model, the OS and
 * the platform but has no notion of form factor, so a tablet self-registered as
 * a phone. Android's own rule is the smallest screen width: 600dp and up is a
 * tablet (https://developer.android.com/guide/topics/large-screens). The raw
 * signal is reported as-is; the web side decides the word to show.
 */
@CapacitorPlugin(name = "JarvisDeviceInfo")
public class DeviceInfoPlugin extends Plugin {

    /** "tablet" or "phone" from the screen width, or null when unreadable. */
    @PluginMethod
    public void getFormFactor(PluginCall call) {
        JSObject ret = new JSObject();
        Configuration config = getContext().getResources().getConfiguration();
        int widthDp = config.smallestScreenWidthDp;
        // A missing width (0) means the platform did not report one; return
        // null rather than guess a form factor from the model name.
        if (widthDp <= 0) {
            ret.put("formFactor", JSONObject.NULL);
        } else {
            ret.put("formFactor", DeviceNoun.forWidth(widthDp));
        }
        call.resolve(ret);
    }

    /** Build-time app flavor (full/beloved/family/kiosk or custom) for update routing. */
    @PluginMethod
    public void getAppInfo(PluginCall call) {
        JSObject ret = new JSObject();
        String flavor = "full";
        String defaultStartRoute = "";
        try {
            flavor = getContext().getString(R.string.jarvis_app_flavor);
        } catch (Exception ignored) {
            // Resource missing in an older build: treat as full.
        }
        try {
            defaultStartRoute = getContext().getString(R.string.jarvis_default_start_route);
        } catch (Exception ignored) {
            // Resource missing in an older build: no forced route.
        }
        if (flavor == null || flavor.trim().isEmpty()) flavor = "full";
        if (defaultStartRoute == null) defaultStartRoute = "";
        ret.put("appFlavor", flavor.trim().toLowerCase());
        ret.put("defaultStartRoute", defaultStartRoute.trim());
        call.resolve(ret);
    }

    /**
     * Launch an installed companion split APK (beloved/family/kiosk) from the main ("full") app.
     * Resolves launched=false when not running in the full app or when the companion APK is absent.
     */
    @PluginMethod
    public void launchCompanionApp(PluginCall call) {
        JSObject ret = new JSObject();
        String currentFlavor = "full";
        try {
            currentFlavor = getContext().getString(R.string.jarvis_app_flavor);
        } catch (Exception ignored) {
            // Older build: treat as full.
        }
        if (currentFlavor == null || currentFlavor.trim().isEmpty()) {
            currentFlavor = "full";
        } else {
            currentFlavor = currentFlavor.trim().toLowerCase();
        }
        String targetFlavor = call.getString("flavor", "");
        targetFlavor = targetFlavor == null ? "" : targetFlavor.trim().toLowerCase();
        String targetPkg = companionPackageForFlavor(targetFlavor);
        if (!"full".equals(currentFlavor) || targetPkg == null) {
            ret.put("launched", false);
            call.resolve(ret);
            return;
        }
        PackageManager pm = getContext().getPackageManager();
        Intent launchIntent = pm.getLaunchIntentForPackage(targetPkg);
        if (launchIntent == null) {
            ret.put("launched", false);
            ret.put("packageName", targetPkg);
            call.resolve(ret);
            return;
        }
        launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        String route = call.getString("route", "");
        if (route != null) {
            route = route.trim();
            if (!route.isEmpty() && route.startsWith("/")) {
                launchIntent.putExtra(PushNotifier.EXTRA_OPEN_PATH, route);
            }
        }
        try {
            getContext().startActivity(launchIntent);
            ret.put("launched", true);
        } catch (Exception ignored) {
            ret.put("launched", false);
        }
        ret.put("packageName", targetPkg);
        call.resolve(ret);
    }

        /** Package name for a companion split APK flavor, or null when unknown. */
    static String companionPackageForFlavor(String flavor) {
        if ("beloved".equals(flavor)) return "com.jarvisos.app.beloved";
        if ("family".equals(flavor)) return "com.jarvisos.app.family";
        if ("bible".equals(flavor)) return "com.jarvisos.app.bible";
        if ("kiosk".equals(flavor)) return "com.jarvisos.app.kiosk";
        return null;
    }
}
