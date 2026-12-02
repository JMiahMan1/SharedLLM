package com.jarvisos.app;

import java.io.UnsupportedEncodingException;
import java.net.URLDecoder;

/**
 * Which launcher shortcut a notification belongs to: the section icon whose
 * page its tap opens, or one game's icon when the page is that game.
 *
 * <p>Android launchers badge a whole package, so every Jarvis notification
 * used to light the same dot. A notification that carries the shortcut id of
 * its section lets launchers that attribute a notification to a shortcut
 * (Pixel and Launcher3) badge only that icon; the section widget draws its own
 * count everywhere else.
 *
 * <p>Pure, so the mapping from every route to its shortcut is tested on the
 * JVM without an Android runtime.
 */
final class NotificationSections {

    static final String FAMILY = "section:family";

    private NotificationSections() {}

    /**
     * The shortcut id a notification's open path belongs to, or null when the
     * page is not one of the app icons. The ids are the ones the home-screen
     * shortcuts already use ({@code section:<id>} and {@code game:<slug>}).
     */
    static String shortcutId(String path) {
        String route = route(path);
        if (route.isEmpty()) return null;
        if ("/family".equals(route)) {
            String play = query(path, "play");
            if (play != null && ShortcutPaths.validGameId(ShortcutPaths.gameId(play))) {
                return ShortcutPaths.gameId(play);
            }
            return "games".equals(query(path, "tab")) ? AppSections.SHORTCUT_PREFIX + "games" : FAMILY;
        }
        String best = null;
        int bestLength = -1;
        for (AppSections.Section section : AppSections.ALL) {
            String candidate = route(section.route);
            if (candidate.isEmpty() || "/family".equals(candidate)) continue;
            if (matches(route, candidate) && candidate.length() > bestLength) {
                best = section.shortcutId();
                bestLength = candidate.length();
            }
        }
        return best;
    }

    /** The family chat's shortcut id, for a notice that has no path of its own. */
    static String familyShortcutId() {
        return FAMILY;
    }

    /** The page part of an address, without its query or anchor. */
    static String route(String path) {
        if (path == null || path.isEmpty() || path.charAt(0) != '/') return "";
        int end = path.length();
        int query = path.indexOf('?');
        if (query >= 0 && query < end) end = query;
        int hash = path.indexOf('#');
        if (hash >= 0 && hash < end) end = hash;
        return path.substring(0, end);
    }

    private static boolean matches(String route, String sectionRoute) {
        if (!route.startsWith(sectionRoute)) return false;
        return route.length() == sectionRoute.length()
                || route.charAt(sectionRoute.length()) == '/';
    }

    /** A query parameter's decoded value, or null when it is missing or empty. */
    static String query(String path, String name) {
        if (path == null || name == null) return null;
        int start = path.indexOf('?');
        if (start < 0) return null;
        int end = path.indexOf('#', start);
        String query = end < 0 ? path.substring(start + 1) : path.substring(start + 1, end);
        for (String pair : query.split("&")) {
            int equals = pair.indexOf('=');
            if (equals <= 0) continue;
            if (!name.equals(decode(pair.substring(0, equals)))) continue;
            String value = decode(pair.substring(equals + 1));
            return value.isEmpty() ? null : value;
        }
        return null;
    }

    private static String decode(String value) {
        try {
            return URLDecoder.decode(value, "UTF-8");
        } catch (UnsupportedEncodingException | IllegalArgumentException e) {
            return value;
        }
    }
}
