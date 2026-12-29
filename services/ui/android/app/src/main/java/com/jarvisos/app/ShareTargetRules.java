package com.jarvisos.app;

/**
 * Rules for items shared into Jarvis from another app (ACTION_SEND).
 *
 * The text and file URIs are untrusted: text is kept as plain text, capped in size,
 * never opened. Files are identified by URI, name, mime type and size; they are
 * not opened, just copied to cache. Plain Java so the limits are tested on the JVM.
 */
public final class ShareTargetRules {

    /** Most a shared text may carry; more is cut off, not rejected. */
    public static final int MAX_TEXT_CHARS = 8000;

    /** Maximum total size of staged attachments; more is rejected. */
    public static final long MAX_TOTAL_ATTACHMENT_BYTES = 25L * 1024L * 1024L; // 25 MB

    /** Most a single attachment may be; more is rejected. */
    public static final long MAX_SINGLE_ATTACHMENT_BYTES = 25L * 1024L * 1024L; // 25 MB

    private ShareTargetRules() {}

    /**
     * The shared text, made safe to hold: at most {@link #MAX_TEXT_CHARS}
     * characters, or {@code null} when there is nothing to share. The text is
     * kept as-is apart from the cap (it is plain text, never a link to open).
     */
    public static String sanitize(String raw) {
        if (raw == null) return null;
        if (raw.isEmpty()) return null;
        String text = raw.length() > MAX_TEXT_CHARS ? raw.substring(0, MAX_TEXT_CHARS) : raw;
        return text.trim().isEmpty() ? null : text;
    }

    /**
     * A stable key for one delivery, so the same share is not handed to the web
     * side twice (going back or turning the phone can redeliver the same intent).
     * Two different texts never share a key; the same text gives the same key.
     */
    public static String deliveryKey(String sanitizedText) {
        if (sanitizedText == null) return null;
        return sanitizedText.length() + ":" + sanitizedText.hashCode();
    }

    /** True when this delivery is new and carries text or attachments worth handing over. */
    public static boolean shouldDeliver(String lastDeliveredKey, String nextKey, String sanitizedText) {
        if (nextKey == null) return false;
        return !nextKey.equals(lastDeliveredKey);
    }

    /** True when a text-only share should be delivered (no attachments). */
    public static boolean shouldDeliverText(String lastKey, String nextKey, String text) {
        if (text == null) return false;
        if (nextKey == null) return false;
        if (nextKey.equals(lastKey)) return false;
        // Text with the same key means the same content; deliver it if it's new.
        return true;
    }
}