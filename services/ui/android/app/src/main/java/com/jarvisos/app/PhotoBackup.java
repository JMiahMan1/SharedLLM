package com.jarvisos.app;

import android.Manifest;
import android.content.ContentUris;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.net.ConnectivityManager;
import android.net.Uri;
import android.os.BatteryManager;
import android.os.Build;
import android.provider.MediaStore;
import android.util.Log;

import com.jarvisos.app.widgets.WidgetApi;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.BooleanSupplier;

/**
 * Copies this phone's photos and videos to its owner's own Nextcloud, through the family server.
 *
 * It belongs to the person who switched it on: on a tablet that several people use, nobody's photos ever go
 * to whoever signs in next. It only reads from the gallery. {@link PhotoBackupPass} decides what goes,
 * {@link PhotoBackupLedger} remembers it, {@link PhotoBackupWorker} runs it while the app is closed.
 */
final class PhotoBackup {
    private static final String TAG = "PhotoBackup";

    static final String PREFS = "photo_backup";
    private static final String KEY_OWNER = "owner";
    private static final String KEY_WIFI_ONLY = "wifi_only";
    private static final String KEY_CHARGING_ONLY = "charging_only";
    private static final String KEY_VIDEOS_TOO = "videos_too";
    private static final String KEY_ALBUMS = "albums";
    /** Only what was added to the phone from this second on; 0 for everything. */
    private static final String KEY_SINCE = "since";
    private static final String KEY_PAUSED_UNTIL = "paused_until";
    private static final String KEY_LAST_SAVED_AT = "last_saved_at";
    private static final String KEY_LAST_SAVED_NAME = "last_saved_name";
    private static final String KEY_PROBLEM = "problem";

    private static final int CONNECT_TIMEOUT_MS = 15_000;
    /** The server passes a long video on to Nextcloud before it answers. */
    private static final int READ_TIMEOUT_MS = 15 * 60_000;
    private static final int PIECE = 64 * 1024;

    private static final AtomicBoolean RUNNING = new AtomicBoolean();

    private PhotoBackup() {}

    static SharedPreferences prefs(Context context) {
        return context.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    // ---- What the person chose -------------------------------------------

    static String signedIn(Context context) {
        String name = TokenBridgePlugin.prefs(context).getString(TokenBridgePlugin.KEY_USERNAME, "");
        return name == null ? "" : name.trim().toLowerCase(Locale.ROOT);
    }

    private static String owner(Context context) {
        return prefs(context).getString(KEY_OWNER, "");
    }

    static boolean enabled(Context context) {
        return !owner(context).isEmpty();
    }

    /** Switches it on for whoever is signed in; {@code olderToo} null keeps an earlier answer. False when nobody is. */
    static boolean switchOn(Context context, Boolean olderToo) {
        String me = signedIn(context);
        if (me.isEmpty()) return false;
        SharedPreferences.Editor change = prefs(context).edit();
        // Another person's choices on the same tablet are not this person's.
        if (!me.equals(prefs(context).getString("choices_of", ""))) change.clear();
        if (olderToo != null) change.putLong(KEY_SINCE, olderToo ? 0L : System.currentTimeMillis() / 1000L);
        change.putString(KEY_OWNER, me).putString("choices_of", me).remove(KEY_PAUSED_UNTIL).remove(KEY_PROBLEM).commit();
        return true;
    }

    static void switchOff(Context context) {
        prefs(context).edit().remove(KEY_OWNER).commit();
    }

    static boolean wifiOnly(Context context) {
        return prefs(context).getBoolean(KEY_WIFI_ONLY, true);
    }

    static boolean chargingOnly(Context context) {
        return prefs(context).getBoolean(KEY_CHARGING_ONLY, false);
    }

    static boolean videosToo(Context context) {
        return prefs(context).getBoolean(KEY_VIDEOS_TOO, false);
    }

    static Set<String> albums(Context context) {
        return PhotoBackupRules.allowed(prefs(context).getStringSet(KEY_ALBUMS, PhotoBackupRules.defaultChosen()));
    }

    /** Null leaves a choice as it is. */
    static void choose(Context context, Boolean wifiOnly, Boolean chargingOnly, Boolean videosToo, Boolean olderToo, List<String> albums) {
        SharedPreferences.Editor change = prefs(context).edit();
        if (wifiOnly != null) change.putBoolean(KEY_WIFI_ONLY, wifiOnly);
        if (chargingOnly != null) change.putBoolean(KEY_CHARGING_ONLY, chargingOnly);
        if (videosToo != null) change.putBoolean(KEY_VIDEOS_TOO, videosToo);
        if (olderToo != null) change.putLong(KEY_SINCE, olderToo ? 0L : System.currentTimeMillis() / 1000L);
        if (albums != null) change.putStringSet(KEY_ALBUMS, new HashSet<>(PhotoBackupRules.allowed(albums)));
        change.commit();
    }

    static void pause(Context context, long millis) {
        prefs(context).edit().putLong(KEY_PAUSED_UNTIL, millis <= 0 ? 0L : System.currentTimeMillis() + millis).commit();
    }

    // ---- Whether it may go on --------------------------------------------

    static String waiting(Context context) {
        String me = signedIn(context);
        return PhotoBackupRules.waiting(enabled(context), !me.isEmpty() && GuardApi.prefs(context).getString(TokenBridgePlugin.KEY_API_KEY, null) != null,
                me.equals(owner(context)), prefs(context).getLong(KEY_PAUSED_UNTIL, 0L) > System.currentTimeMillis(),
                PhotoScan.hasMediaAccess(context), wifiOnly(context), unmetered(context), chargingOnly(context), charging(context));
    }

    private static boolean unmetered(Context context) {
        ConnectivityManager net = context.getSystemService(ConnectivityManager.class);
        return net != null && net.getActiveNetwork() != null && !net.isActiveNetworkMetered();
    }

    private static boolean charging(Context context) {
        BatteryManager battery = context.getSystemService(BatteryManager.class);
        return battery != null && battery.isCharging();
    }

    /** Android leaves the place out of a photo unless this was allowed as well. */
    static boolean mayReadPlaces(Context context) {
        return Build.VERSION.SDK_INT < 29
                || context.checkSelfPermission(Manifest.permission.ACCESS_MEDIA_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    /** Android 14 lets a person hand over single photos; then the backup sees only those. */
    static boolean onlySelected(Context context) {
        return Build.VERSION.SDK_INT >= 34 && PhotoScan.hasMediaAccess(context)
                && context.checkSelfPermission("android.permission.READ_MEDIA_IMAGES") != PackageManager.PERMISSION_GRANTED;
    }

    // ---- A run -----------------------------------------------------------

    /** Null when a run is under way already. */
    static PhotoBackupPass.Outcome run(Context context, long budgetMs, BooleanSupplier stopped) {
        Context app = context.getApplicationContext();
        if (!RUNNING.compareAndSet(false, true)) return null;
        try {
            WidgetApi.ensureCredentials(app);
            if (!PhotoBackupRules.WAIT_NONE.equals(waiting(app))) return new PhotoBackupPass.Outcome();
            String owner = owner(app);
            try (PhotoBackupLedger ledger = new PhotoBackupLedger(app, owner) {
                @Override
                public void saved(PhotoBackupPass.Item item, boolean justNow) {
                    super.saved(item, justNow);
                    if (justNow) prefs(app).edit().putLong(KEY_LAST_SAVED_AT, System.currentTimeMillis())
                            .putString(KEY_LAST_SAVED_NAME, item.name).apply();
                }
            }) {
                PhotoBackupPass.Outcome out = new PhotoBackupPass(new Gallery(app, owner, stopped), new Server(app, owner), ledger).run(budgetMs);
                prefs(app).edit().putString(KEY_PROBLEM, out.problem).apply();
                return out;
            }
        } catch (RuntimeException e) {
            Log.w(TAG, "the backup stopped: " + e.getClass().getSimpleName());
            PhotoBackupPass.Outcome out = new PhotoBackupPass.Outcome();
            out.problem = PhotoBackupRules.PROBLEM_SERVER;
            return out;
        } finally {
            RUNNING.set(false);
        }
    }

    private static final class Gallery implements PhotoBackupPass.Phone {
        private final Context app;
        private final String owner;
        private final BooleanSupplier stopped;

        Gallery(Context app, String owner, BooleanSupplier stopped) {
            this.app = app;
            this.owner = owner;
            this.stopped = stopped;
        }

        @Override
        public List<PhotoBackupPass.Item> chosen() {
            return PhotoBackup.chosen(app);
        }

        @Override
        public String waiting() {
            if (stopped.getAsBoolean()) return "stopped";
            // Off and on again for somebody else during the run: this run is still the first person's.
            return owner.equals(owner(app)) ? PhotoBackup.waiting(app) : PhotoBackupRules.WAIT_OTHER_PERSON;
        }

        @Override
        public long now() {
            return System.currentTimeMillis();
        }

        @Override
        public void measure(PhotoBackupPass.Item item) throws Exception {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            long bytes = 0;
            try (InputStream in = open(app, item)) {
                byte[] piece = new byte[PIECE];
                int n;
                while ((n = in.read(piece)) > 0) {
                    digest.update(piece, 0, n);
                    bytes += n;
                }
            }
            if (bytes == 0) throw new IOException("empty");
            StringBuilder hex = new StringBuilder();
            for (byte b : digest.digest()) hex.append(String.format(Locale.ROOT, "%02x", b));
            item.sha256 = hex.toString();
            item.bytes = bytes;
        }
    }

    private static final class Server implements PhotoBackupPass.Server {
        private final Context app;
        private final String owner;

        Server(Context app, String owner) {
            this.app = app;
            this.owner = owner;
        }

        @Override
        public PhotoBackupPass.Known known(List<PhotoBackupPass.Item> items) {
            Set<String> hashes = new HashSet<>();
            try {
                JSONArray pictures = new JSONArray();
                for (PhotoBackupPass.Item item : items) {
                    pictures.put(new JSONObject().put("sha256", item.sha256).put("name", name(item)).put("size", item.bytes));
                }
                if (!owner.equals(signedIn(app))) return new PhotoBackupPass.Known(401, hashes, 0);
                GuardApi.HttpResult answer = GuardApi.send(app, "POST", "/api/memories/photos/known",
                        new JSONObject().put("pictures", pictures).toString(), 120_000);
                if (answer == null) return new PhotoBackupPass.Known(401, hashes, 0);
                if (answer.status < 200 || answer.status >= 300) return new PhotoBackupPass.Known(answer.status, hashes, 0);
                JSONObject body = new JSONObject(answer.body);
                JSONArray known = body.getJSONArray("known");
                for (int i = 0; i < known.length(); i++) hashes.add(known.getString(i));
                return new PhotoBackupPass.Known(answer.status, hashes, body.optLong("largest", 0L));
            } catch (Exception e) {
                return new PhotoBackupPass.Known(0, hashes, 0);
            }
        }

        @Override
        public int send(PhotoBackupPass.Item item) {
            SharedPreferences login = GuardApi.prefs(app);
            String key = login.getString(TokenBridgePlugin.KEY_API_KEY, null);
            String server = login.getString(TokenBridgePlugin.KEY_SERVER_URL, null);
            if (key == null || server == null || !owner.equals(signedIn(app))) return 401;
            HttpURLConnection conn = null;
            try {
                conn = (HttpURLConnection) new URL(server.replaceAll("/+$", "") + "/api/memories/photos/mine?name="
                        + URLEncoder.encode(name(item), "UTF-8") + "&taken=" + Math.max(0L, item.taken) + "&sha256=" + item.sha256).openConnection();
                conn.setRequestMethod("POST");
                conn.setConnectTimeout(CONNECT_TIMEOUT_MS);
                conn.setReadTimeout(READ_TIMEOUT_MS);
                conn.setRequestProperty("Authorization", "Bearer " + key);
                conn.setRequestProperty("Content-Type", item.mime);
                conn.setDoOutput(true);
                // Without this the whole video would be held in memory first.
                conn.setFixedLengthStreamingMode(item.bytes);
                try (InputStream in = open(app, item); OutputStream out = conn.getOutputStream()) {
                    byte[] piece = new byte[PIECE];
                    int n;
                    while ((n = in.read(piece)) > 0) out.write(piece, 0, n);
                }
                int status = conn.getResponseCode();
                SignInReset.check(app, status, "", key);
                return status;
            } catch (Exception e) {
                return 0;
            } finally {
                if (conn != null) conn.disconnect();
            }
        }

        private static String name(PhotoBackupPass.Item item) {
            String name = item.name == null || item.name.trim().isEmpty() ? (item.video ? "video.mp4" : "photo.jpg") : item.name;
            return name.length() > 200 ? name.substring(name.length() - 200) : name;
        }
    }

    // ---- The gallery -----------------------------------------------------

    private static InputStream open(Context app, PhotoBackupPass.Item item) throws IOException {
        Uri plain = ContentUris.withAppendedId(collection(item.video), item.id);
        if (Build.VERSION.SDK_INT >= 29 && mayReadPlaces(app)) {
            try {
                InputStream in = app.getContentResolver().openInputStream(MediaStore.setRequireOriginal(plain));
                if (in != null) return in;
            } catch (IOException | RuntimeException e) {
                // Some galleries refuse the original of a file they did not make; the plain one is still the photo.
            }
        }
        InputStream in = app.getContentResolver().openInputStream(plain);
        if (in == null) throw new IOException("no such photo");
        return in;
    }

    private static Uri collection(boolean video) {
        return video ? MediaStore.Video.Media.EXTERNAL_CONTENT_URI : MediaStore.Images.Media.EXTERNAL_CONTENT_URI;
    }

    private static List<PhotoBackupPass.Item> gallery(Context app, boolean video) {
        List<PhotoBackupPass.Item> out = new ArrayList<>();
        String[] columns = {MediaStore.MediaColumns._ID, MediaStore.MediaColumns.DISPLAY_NAME, MediaStore.MediaColumns.MIME_TYPE,
            MediaStore.MediaColumns.SIZE, MediaStore.MediaColumns.DATE_ADDED, MediaStore.MediaColumns.DATE_MODIFIED,
            "datetaken", "bucket_display_name"};
        try (Cursor c = app.getContentResolver().query(collection(video), columns, null, null, null)) {
            while (c != null && c.moveToNext()) {
                PhotoBackupPass.Item item = new PhotoBackupPass.Item();
                item.video = video;
                item.id = c.getLong(0);
                item.name = c.getString(1);
                item.mime = c.getString(2) == null ? (video ? "video/mp4" : "image/jpeg") : c.getString(2);
                item.size = c.getLong(3);
                item.added = c.getLong(4);
                item.changed = c.getLong(5);
                item.taken = c.getLong(6) > 0 ? c.getLong(6) / 1000L : item.changed > 0 ? item.changed : item.added;
                item.album = c.getString(7);
                out.add(item);
            }
        } catch (RuntimeException e) {
            // Without the permission for this kind there is nothing of it to see.
            Log.w(TAG, "the gallery could not be read: " + e.getClass().getSimpleName());
        }
        return out;
    }

    private static List<PhotoBackupPass.Item> chosen(Context app) {
        Set<String> albums = albums(app);
        boolean videosToo = videosToo(app);
        long since = prefs(app).getLong(KEY_SINCE, 0L);
        List<PhotoBackupPass.Item> all = gallery(app, false);
        if (videosToo) all.addAll(gallery(app, true));
        List<PhotoBackupPass.Item> out = new ArrayList<>();
        for (PhotoBackupPass.Item item : all) {
            if (item.added >= since && PhotoBackupRules.shouldSend(item.album, item.video, albums, videosToo)) out.add(item);
        }
        return out;
    }

    /** The phone's albums with how much is in each; what is chosen stays in the list even when it is empty. */
    static JSONArray offered(Context app) throws JSONException {
        Map<String, Integer> counts = new TreeMap<>(String.CASE_INSENSITIVE_ORDER);
        for (String album : albums(app)) counts.put(album, 0);
        List<PhotoBackupPass.Item> all = gallery(app, false);
        all.addAll(gallery(app, true));
        for (PhotoBackupPass.Item item : all) {
            if (PhotoBackupRules.albumAllowed(item.album)) counts.merge(item.album.trim(), 1, Integer::sum);
        }
        JSONArray out = new JSONArray();
        for (Map.Entry<String, Integer> one : counts.entrySet()) {
            out.put(new JSONObject().put("name", one.getKey()).put("count", one.getValue()));
        }
        return out;
    }

    // ---- What the card shows ---------------------------------------------

    static JSONObject state(Context context) throws JSONException {
        Context app = context.getApplicationContext();
        SharedPreferences p = prefs(app);
        boolean mine = enabled(app) && owner(app).equals(signedIn(app));
        JSONObject out = new JSONObject()
                .put("enabled", mine)
                // Somebody else's backup on a shared tablet: said, without a name or a number.
                .put("otherPerson", enabled(app) && !mine)
                .put("permission", PhotoScan.hasMediaAccess(app))
                .put("onlySelected", onlySelected(app))
                .put("places", mayReadPlaces(app));
        if (!mine) return out;
        int left = 0;
        int saved;
        int refused;
        try (PhotoBackupLedger ledger = new PhotoBackupLedger(app, owner(app))) {
            Set<String> settled = ledger.settled();
            for (PhotoBackupPass.Item item : chosen(app)) if (!settled.contains(item.key())) left++;
            saved = ledger.savedCount();
            refused = ledger.refusedCount();
        }
        return out.put("wifiOnly", wifiOnly(app))
                .put("chargingOnly", chargingOnly(app))
                .put("videosToo", videosToo(app))
                .put("olderToo", p.getLong(KEY_SINCE, 0L) == 0L)
                .put("albums", new JSONArray(albums(app)))
                .put("running", RUNNING.get())
                .put("waiting", waiting(app))
                .put("problem", p.getString(KEY_PROBLEM, ""))
                .put("left", left).put("saved", saved).put("refused", refused)
                .put("lastSavedAt", p.getLong(KEY_LAST_SAVED_AT, 0L))
                .put("lastSavedName", p.getString(KEY_LAST_SAVED_NAME, ""));
    }
}
