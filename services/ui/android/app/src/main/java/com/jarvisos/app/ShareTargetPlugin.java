package com.jarvisos.app;

import android.content.Intent;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * Receives plain text shared into Jarvis (ACTION_SEND) and hands it to the web
 * side once. The web side shows a "Share to" sheet; nothing is sent until the
 * person chooses a conversation and taps Send.
 */
@CapacitorPlugin(name = "ShareTarget")
public class ShareTargetPlugin extends Plugin {

    /** Marks an intent that was already handed over, so a redelivery is ignored. */
    static final String EXTRA_CONSUMED = "com.jarvisos.app.SHARE_CONSUMED";

    private static volatile String pendingText;
    private static volatile String lastKey;

    /** The loaded plugin, so a share that arrives while Jarvis is open reaches the page. */
    private static volatile ShareTargetPlugin current;

    @Override
    public void load() {
        super.load();
        current = this;
    }

    /** The text a share asked to send before this WebView was listening; null when none. */
    @PluginMethod
    public void takePending(PluginCall call) {
        String text = takePending();
        JSObject ret = new JSObject();
        if (text != null) ret.put("text", text);
        call.resolve(ret);
    }

    /** Drop a pending share the person cancelled. */
    @PluginMethod
    public void clear(PluginCall call) {
        clearPending();
        call.resolve();
    }

    /**
     * Pull a shared text out of an ACTION_SEND intent and hold it for the web
     * side. Returns true when a new share was accepted.
     */
    static boolean accept(Intent intent) {
        if (intent == null) return false;
        if (!Intent.ACTION_SEND.equals(intent.getAction())) return false;
        String type = intent.getType();
        if (type == null || !type.toLowerCase().startsWith("text/")) return false;
        if (intent.getBooleanExtra(EXTRA_CONSUMED, false)) return false;
        // Opened again from the recent apps after Android closed Jarvis: the old intent comes back without our mark.
        if ((intent.getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0) return false;

        CharSequence extra = intent.getCharSequenceExtra(Intent.EXTRA_TEXT);
        String sanitized = ShareTargetRules.sanitize(extra == null ? null : extra.toString());
        String key = ShareTargetRules.deliveryKey(sanitized);
        if (!ShareTargetRules.shouldDeliver(lastKey, key, sanitized)) return false;

        intent.putExtra(EXTRA_CONSUMED, true);
        return hold(sanitized, key);
    }

    static synchronized boolean hold(String text, String key) {
        if (!ShareTargetRules.shouldDeliver(lastKey, key, text)) return false;
        lastKey = key;
        pendingText = text;
        ShareTargetPlugin plugin = current;
        if (plugin != null) {
            JSObject data = new JSObject();
            data.put("text", text);
            plugin.notifyListeners("shareReceived", data, true);
        }
        return true;
    }

    /** The held text, and only once: the caller owns it from here. */
    static synchronized String takePending() {
        String text = pendingText;
        pendingText = null;
        // Allow the same text to be shared again later (a fresh share), while
        // a redelivered intent is still blocked by EXTRA_CONSUMED on the intent.
        lastKey = null;
        return text;
    }

    static synchronized void clearPending() {
        pendingText = null;
        // Clearing is a user action (cancel); the next share may be the same text.
        lastKey = null;
    }

    /** For the JVM tests: reset static state. */
    static synchronized void resetForTest() {
        pendingText = null;
        lastKey = null;
        current = null;
    }

    static synchronized String peekPendingForTest() {
        return pendingText;
    }

    static synchronized String lastKeyForTest() {
        return lastKey;
    }
}
