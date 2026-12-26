package com.jarvisos.app;

import java.util.regex.Pattern;

/**
 * The pages a home-screen shortcut may open.
 *
 * <p>Only pages that are safe to show on a lock screen and that the SPA routes
 * are allowed: a conversation, Beloved (locked until its owner opens it), one
 * game, or the media player. Everything else
 * is refused, so a shortcut can never be talked into opening an arbitrary URL.
 *
 * <p>Pure, so the allow-list is tested on the JVM.
 */
public final class ShortcutPaths {

    static final String CHAT_PREFIX = "/family?chat=";
    static final String GAME_PREFIX = "/family?tab=games&play=";
    static final String MEDIA_PATH = "/media";
    static final String BELOVED_PATH = "/beloved";

    static final String CHAT_ID_PREFIX = "chat:";
    static final String GAME_ID_PREFIX = "game:";
    static final String MEDIA_ID_PREFIX = "media:";

    /** Arcade slugs: letters, digits, a few separators and percent escapes. */
    private static final Pattern SLUG = Pattern.compile("[A-Za-z0-9._~%-]{1,80}");

    private ShortcutPaths() {}

    /** A conversation in the Family hub, or Beloved, which is the private chat on a page of its own. */
    public static boolean validChatPath(String path) {
        if (BELOVED_PATH.equals(path)) return true;
        return path != null && path.startsWith(CHAT_PREFIX) && path.length() > CHAT_PREFIX.length();
    }

    /** One game on the Family Games shelf, with no extra query parameters. */
    public static boolean validGamePath(String path) {
        if (path == null || !path.startsWith(GAME_PREFIX)) return false;
        String slug = path.substring(GAME_PREFIX.length());
        return SLUG.matcher(slug).matches();
    }

    /** The media player's home page. */
    public static boolean validMediaPath(String path) {
        return MEDIA_PATH.equals(path);
    }

    public static boolean validPath(String path) {
        return validChatPath(path) || validGamePath(path) || validMediaPath(path);
    }

    public static boolean validChatId(String id) {
        return id != null && id.startsWith(CHAT_ID_PREFIX) && id.length() > CHAT_ID_PREFIX.length();
    }

    public static boolean validGameId(String id) {
        if (id == null || !id.startsWith(GAME_ID_PREFIX)) return false;
        return SLUG.matcher(id.substring(GAME_ID_PREFIX.length())).matches();
    }

    public static boolean validMediaId(String id) {
        return id != null && id.startsWith(MEDIA_ID_PREFIX) && id.length() > MEDIA_ID_PREFIX.length();
    }

    public static boolean validId(String id) {
        return validChatId(id) || validGameId(id) || validMediaId(id);
    }

    public static String gamePath(String slug) {
        return GAME_PREFIX + slug;
    }

    public static String gameId(String slug) {
        return GAME_ID_PREFIX + slug;
    }

    public static String mediaPath() {
        return MEDIA_PATH;
    }
}
