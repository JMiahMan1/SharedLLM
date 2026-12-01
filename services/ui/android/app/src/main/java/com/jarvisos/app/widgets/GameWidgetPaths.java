package com.jarvisos.app.widgets;

import java.io.UnsupportedEncodingException;
import java.net.URLEncoder;

/**
 * The page a single-game widget opens. Pure, so the path is tested on the JVM
 * without an Android runtime.
 */
public final class GameWidgetPaths {

    static final String PREFIX = "/family?tab=games&play=";
    static final String SHELF = "/family?tab=games";

    private GameWidgetPaths() {}

    /** The game's page, or the shelf when the widget has no game yet. */
    public static String path(String slug) {
        if (slug == null || slug.trim().isEmpty()) return SHELF;
        return PREFIX + encode(slug.trim());
    }

    static String encode(String value) {
        try {
            return URLEncoder.encode(value, "UTF-8").replace("+", "%20");
        } catch (UnsupportedEncodingException e) {
            // UTF-8 is always there.
            return value;
        }
    }
}
