package com.jarvisos.app;

import android.content.ClipData;
import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.provider.OpenableColumns;
import android.util.Log;

import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.List;

/**
 * Receives text, images, video and files shared into Jarvis (ACTION_SEND) and hands them to the web
 * side once. The web side shows a "Share to" sheet; nothing is sent until the
 * person chooses a conversation and taps Send.
 */
@CapacitorPlugin(name = "ShareTarget")
public class ShareTargetPlugin extends Plugin {

    /** Marks an intent that was already handed over, so a redelivery is ignored. */
    static final String EXTRA_CONSUMED = "com.jarvisos.app.SHARE_CONSUMED";

    private static volatile SharePayload pendingPayload;
    private static volatile String lastKey;

    /** The loaded plugin, so a share that arrives while Jarvis is open reaches the page. */
    private static volatile ShareTargetPlugin current;

    /** Payload structure for sharing. */
    public static class SharePayload {
        public String text;
        public List<Attachment> attachments = new ArrayList<>();

        public SharePayload() {}

        public SharePayload(String text) {
            this.text = text;
        }
    }

    /** An attachment shared in from another app. */
    public static class Attachment {
        public String name;
        public String mimeType;
        public long size;
        public String uri; // content:// URI in app cache after copying

        public Attachment() {}

        public Attachment(String name, String mimeType, long size, String uri) {
            this.name = name;
            this.mimeType = mimeType;
            this.size = size;
            this.uri = uri;
        }
    }

    @Override
    public void load() {
        super.load();
        current = this;
    }

    /** The share payload a share asked to send before this WebView was listening; null when none. */
    @PluginMethod
    public void takePending(PluginCall call) {
        SharePayload payload = takePending();
        JSObject ret = new JSObject();
        if (payload != null) {
            if (payload.text != null) ret.put("text", payload.text);
            if (!payload.attachments.isEmpty()) {
                JSArray arr = new JSArray();
                for (Attachment a : payload.attachments) {
                    JSObject obj = new JSObject();
                    obj.put("name", a.name);
                    obj.put("mimeType", a.mimeType);
                    obj.put("size", a.size);
                    obj.put("uri", a.uri);
                    arr.put(obj);
                }
                ret.put("attachments", arr);
            }
        }
        call.resolve(ret);
    }

    /** Drop a pending share the person cancelled. */
    @PluginMethod
    public void clear(PluginCall call) {
        clearPending();
        call.resolve();
    }

    /**
     * Pull a shared item(s) out of an ACTION_SEND intent and hold it for the web
     * side. Returns true when a new share was accepted.
     */
    static boolean accept(Intent intent) {
        if (intent == null) return false;
        if (!Intent.ACTION_SEND.equals(intent.getAction()) && !Intent.ACTION_SEND_MULTIPLE.equals(intent.getAction())) return false;
        if (intent.getBooleanExtra(EXTRA_CONSUMED, false)) return false;
        // Opened again from the recent apps after Android closed Jarvis: the old intent comes back without our mark.
        if ((intent.getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0) return false;

        String type = intent.getType();
        SharePayload payload = new SharePayload();

        // Handle text/plain
        String text = null;
        String key = null;
        // Handle text/plain (may be null for attachment-only shares)
        CharSequence extra = intent.getCharSequenceExtra(Intent.EXTRA_TEXT);
        text = ShareTargetRules.sanitize(extra == null ? null : extra.toString());

        // Handle text/plain (may be null for attachment-only shares)
        CharSequence extra = intent.getCharSequenceExtra(Intent.EXTRA_TEXT);
        text = ShareTargetRules.sanitize(extra == null ? null : extra.toString());
        List<Attachment> attachments = new ArrayList<>();

        // Handle ACTION_SEND_MULTIPLE for files
        if (Intent.ACTION_SEND_MULTIPLE.equals(intent.getAction())) {
            ArrayList<Uri> uris = intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
            if (uris != null) {
                for (Uri uri : uris) {
                    Attachment a = copyToCache(getAppContext(), uri, type);
                    if (a != null) {
                        attachments.add(a);
                    }
                }
            }
        } else {
            // Single item: could be text or a file
            Uri streamUri = intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (streamUri != null) {
                Attachment a = copyToCache(getAppContext(), streamUri, type);
                if (a != null) {
                    attachments.add(a);
                }
            }
        }

        // If we have attachments, text is only a caption (capped)
        if (!attachments.isEmpty() && text != null && text.length() > ShareTargetRules.MAX_TEXT_CHARS) {
            text = text.substring(0, ShareTargetRules.MAX_TEXT_CHARS);
        }

        // Check total size cap
        long totalSize = 0;
        for (Attachment a : attachments) {
            totalSize += a.size;
        }
        if (totalSize > ShareTargetRules.MAX_TOTAL_ATTACHMENT_BYTES) {
            return false; // Reject oversized batches
        }

        // Update key for dedupe if we have attachments
        if (!attachments.isEmpty()) {
            key = "attachments:" + attachments.hashCode() + (text != null ? ":" + text.hashCode() : "");
        }

        if (!ShareTargetRules.shouldDeliver(lastKey, key, text)) return false;

        intent.putExtra(EXTRA_CONSUMED, true);

        payload.text = text;
        payload.attachments = attachments;

        return hold(payload, key);
    }

    /** Copy a content URI to app-private cache and return an attachment descriptor. */
    static Attachment copyToCache(Context ctx, Uri uri, String declaredMimeType) {
        if (uri == null) return null;
        try {
            ContentResolver resolver = ctx.getContentResolver();
            String mimeType = declaredMimeType;
            if (mimeType == null || mimeType.isEmpty()) {
                mimeType = resolver.getType(uri);
            }
            if (mimeType == null) mimeType = "application/octet-stream";

            // Get display name and size
            String name = getDisplayName(ctx, uri);
            long size = getFileSize(ctx, uri);

            // Check against limits
            if (size > ShareTargetRules.MAX_SINGLE_ATTACHMENT_BYTES) {
                return null; // Reject oversized single item
            }

            // Create cache file
            String cacheName = System.currentTimeMillis() + "_" + name;
            File cacheDir = new File(ctx.getCacheDir(), "share_targets");
            if (!cacheDir.exists()) cacheDir.mkdirs();
            File cacheFile = new File(cacheDir, cacheName);

            try (InputStream in = resolver.openInputStream(uri);
                 FileOutputStream out = new FileOutputStream(cacheFile)) {
                if (in == null) return null;
                byte[] buffer = new byte[8192];
                int read;
                while ((read = in.read(buffer)) != -1) {
                    out.write(buffer, 0, read);
                }
            }

            // Return content:// URI for the cached file via FileProvider
            String authority = ctx.getPackageName() + ".fileprovider";
            Uri fileUri = androidx.core.content.FileProvider.getUriForFile(ctx, authority, cacheFile);
            return new Attachment(name, mimeType, size, fileUri.toString());
        } catch (Exception e) {
            Log.w("ShareTargetPlugin", "Failed to copy shared file", e);
            return null;
        }
    }

    /** Get the display name for a content URI. */
    static String getDisplayName(Context ctx, Uri uri) {
        try (Cursor cursor = ctx.getContentResolver().query(uri, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (cursor != null && cursor.moveToFirst()) {
                int idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (idx >= 0) return cursor.getString(idx);
            }
        } catch (Exception ignored) {}
        // Fallback: use last path segment or generic name
        String last = uri.getLastPathSegment();
        if (last != null && !last.isEmpty()) return last;
        return "shared_file";
    }

    /** Get the size for a content URI. */
    static long getFileSize(Context ctx, Uri uri) {
        try (Cursor cursor = ctx.getContentResolver().query(uri, new String[]{OpenableColumns.SIZE}, null, null, null)) {
            if (cursor != null && cursor.moveToFirst()) {
                int idx = cursor.getColumnIndex(OpenableColumns.SIZE);
                if (idx >= 0) return cursor.getLong(idx);
            }
        } catch (Exception ignored) {}
        return 0;
    }

    static Context getAppContext() {
        Context ctx = getCurrentActivity().getApplicationContext();
        return ctx;
    }

    static synchronized boolean hold(SharePayload payload, String key) {
        if (!ShareTargetRules.shouldDeliver(lastKey, key, payload.text)) return false;
        lastKey = key;
        pendingPayload = payload;
        ShareTargetPlugin plugin = current;
        if (plugin != null) {
            JSObject data = new JSObject();
            if (payload.text != null) data.put("text", payload.text);
            if (!payload.attachments.isEmpty()) {
                JSArray arr = new JSArray();
                for (Attachment a : payload.attachments) {
                    JSObject obj = new JSObject();
                    obj.put("name", a.name);
                    obj.put("mimeType", a.mimeType);
                    obj.put("size", a.size);
                    obj.put("uri", a.uri);
                    arr.put(obj);
                }
                data.put("attachments", arr);
            }
            plugin.notifyListeners("shareReceived", data, true);
        }
        return true;
    }

    /** The held payload, and only once: the caller owns it from here. */
    static synchronized SharePayload takePending() {
        SharePayload payload = pendingPayload;
        pendingPayload = null;
        // Allow the same content to be shared again later (a fresh share), while
        // a redelivered intent is still blocked by EXTRA_CONSUMED on the intent.
        lastKey = null;
        return payload;
    }

    static synchronized void clearPending() {
        pendingPayload = null;
        // Clearing is a user action (cancel); the next share may be the same content.
        lastKey = null;
    }

    /** For the JVM tests: reset static state. */
    static synchronized void resetForTest() {
        pendingPayload = null;
        lastKey = null;
        current = null;
    }

    static synchronized SharePayload peekPendingForTest() {
        return pendingPayload;
    }

    static synchronized String lastKeyForTest() {
        return lastKey;
    }
}