package com.jarvisos.app;

import android.Manifest;
import android.content.Context;
import android.os.Build;

import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import org.json.JSONException;

import java.util.ArrayList;
import java.util.List;

/** The "Photo backup" card in Settings: its state, its choices and "Back up now". See {@link PhotoBackup}. */
@CapacitorPlugin(name = "PhotoBackup")
public class PhotoBackupPlugin extends Plugin {
    private static final int ACCESS_REQUEST_CODE = 0x10C2;
    /** With the app open there is no limit of Android's; long videos get their time here. */
    private static final long OPEN_APP_BUDGET_MS = 60 * 60_000L;

    private PluginCall waitingForAccess;

    @PluginMethod
    public void getState(PluginCall call) {
        answer(call);
    }

    /** Asks for the photos (the only place that does) and switches it on for whoever is signed in. */
    @PluginMethod
    public void switchOn(PluginCall call) {
        List<String> needed = new ArrayList<>();
        Context app = app();
        if (Build.VERSION.SDK_INT >= 33) {
            // Asked again when only single photos were allowed, so that all of them can be.
            if (!PhotoScan.hasImageAccess(app) || !PhotoScan.hasVideoAccess(app) || PhotoBackup.onlySelected(app)) {
                needed.add("android.permission.READ_MEDIA_IMAGES");
                needed.add("android.permission.READ_MEDIA_VIDEO");
                if (Build.VERSION.SDK_INT >= 34) needed.add("android.permission.READ_MEDIA_VISUAL_USER_SELECTED");
            }
        } else if (!PhotoScan.hasMediaAccess(app)) {
            needed.add(Manifest.permission.READ_EXTERNAL_STORAGE);
        }
        if (!PhotoBackup.mayReadPlaces(app)) needed.add(Manifest.permission.ACCESS_MEDIA_LOCATION);
        if (needed.isEmpty() || getActivity() == null) {
            finishSwitchingOn(call);
            return;
        }
        waitingForAccess = call;
        getActivity().requestPermissions(needed.toArray(new String[0]), ACCESS_REQUEST_CODE);
    }

    @Override
    public void handleRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.handleRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode != ACCESS_REQUEST_CODE || waitingForAccess == null) return;
        PluginCall call = waitingForAccess;
        waitingForAccess = null;
        finishSwitchingOn(call);
    }

    private void finishSwitchingOn(PluginCall call) {
        Context app = app();
        if (!PhotoScan.hasMediaAccess(app)) {
            call.reject("Jarvis may not see your photos yet. Allow Photos and videos for Jarvis in Android's settings.");
            return;
        }
        if (!PhotoBackup.switchOn(app, call.getBoolean("olderToo"))) {
            call.reject("Sign in to Jarvis first.");
            return;
        }
        PhotoBackupWorker.reschedule(app);
        answer(call);
    }

    @PluginMethod
    public void switchOff(PluginCall call) {
        PhotoBackup.switchOff(app());
        PhotoBackupWorker.cancel(app());
        answer(call);
    }

    @PluginMethod
    public void choose(PluginCall call) {
        List<String> albums = null;
        JSArray given = call.getArray("albums", null);
        if (given != null) {
            albums = new ArrayList<>();
            for (int i = 0; i < given.length(); i++) albums.add(given.optString(i));
        }
        PhotoBackup.choose(app(), call.getBoolean("wifiOnly"), call.getBoolean("chargingOnly"), call.getBoolean("videosToo"),
                call.getBoolean("olderToo"), albums);
        if (PhotoBackup.enabled(app())) PhotoBackupWorker.reschedule(app());
        answer(call);
    }

    @PluginMethod
    public void listAlbums(PluginCall call) {
        new Thread(() -> {
            try {
                call.resolve(new JSObject().put("albums", PhotoBackup.offered(app())));
            } catch (JSONException e) {
                call.reject("The albums could not be read.");
            }
        }, "photo-backup-albums").start();
    }

    /** Starts a run and answers at once; the card follows it through {@link #getState}. */
    @PluginMethod
    public void backUpNow(PluginCall call) {
        Context app = app();
        PhotoBackup.pause(app, 0);
        new Thread(() -> PhotoBackup.run(app, OPEN_APP_BUDGET_MS, () -> false), "photo-backup-now").start();
        call.resolve();
    }

    /** {@code hours} of rest, 0 to go on. */
    @PluginMethod
    public void pause(PluginCall call) {
        int hours = call.getInt("hours", 24);
        PhotoBackup.pause(app(), hours * 60L * 60_000L);
        if (hours <= 0 && PhotoBackup.enabled(app())) PhotoBackupWorker.reschedule(app());
        answer(call);
    }

    private Context app() {
        return getContext().getApplicationContext();
    }

    private void answer(PluginCall call) {
        Context app = app();
        new Thread(() -> {
            try {
                call.resolve(JSObject.fromJSONObject(PhotoBackup.state(app)));
            } catch (JSONException | RuntimeException e) {
                call.reject("The photo backup could not be read.");
            }
        }, "photo-backup-state").start();
    }
}
