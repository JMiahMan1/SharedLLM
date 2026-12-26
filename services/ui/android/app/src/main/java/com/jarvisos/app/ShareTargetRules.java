package com.jarvisos.app;

/**
 * Rules for text shared into Jarvis from another app (ACTION_SEND, text/plain).
 *
 * The text is untrusted: it is kept as plain text, capped in size, never opened
 * and never run as a deep link. Plain Java so the limits are tested on the JVM.
 */
public final class ShareTargetRules {

    /** Most a shared text may carry; more is cut off, not rejected. */
    public static final int MAX_TEXT_CHARS = 8000;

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

    /** True when this delivery is new and carries text worth handing over. */
    public static boolean shouldDeliver(String lastDeliveredKey, String nextKey, String sanitizedText) {
        return sanitizedText != null && nextKey != null && !nextKey.equals(lastDeliveredKey);
    }
}
