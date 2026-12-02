package com.jarvisos.app;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Locale;

/**
 * The major apps that each get their own launcher icon: an {@code activity-alias}
 * of MainActivity in AndroidManifest.xml, an adaptive icon and a page to open.
 *
 * <p>One source of truth for the alias names, labels, routes and which icons
 * start in the drawer. Pure (no Android imports) so the JVM tests can check
 * that every alias maps to a route and that the manifest agrees with this list.
 */
public final class AppSections {

    /** MainActivity's own component; opening it is not a section launch. */
    static final String MAIN_ACTIVITY = "com.jarvisos.app.MainActivity";
    /** Alias class names are this prefix plus the capitalised section id. */
    static final String ALIAS_PREFIX = "com.jarvisos.app.AppIcon";
    /** Every section's adaptive icon is {@code mipmap/ic_section_<id>}. */
    static final String ICON_PREFIX = "ic_section_";
    /** A home-screen pin is a shortcut of its own, never a dynamic (long-press) one. */
    static final String SHORTCUT_PREFIX = "section:";

    public static final class Section {
        public final String id;
        public final String label;
        public final String route;
        public final boolean defaultEnabled;

        Section(String id, String label, String route, boolean defaultEnabled) {
            this.id = id;
            this.label = label;
            this.route = route;
            this.defaultEnabled = defaultEnabled;
        }

        /** The activity-alias class that appears in the launcher for this section. */
        public String aliasName() {
            return ALIAS_PREFIX + id.substring(0, 1).toUpperCase(Locale.ROOT) + id.substring(1);
        }

        /** The adaptive icon resource name (mipmap). */
        public String iconName() {
            return ICON_PREFIX + id;
        }

        /** Where a launcher tap on this section's icon goes, like a notification's jarvis://open URI. */
        public String openUri() {
            return DeepLink.OPEN_URI_PREFIX + route;
        }

        /** The pinned home-screen shortcut's id. */
        public String shortcutId() {
            return SHORTCUT_PREFIX + id;
        }
    }

    /**
     * Drawer order. The eight defaults keep the drawer useful without flooding
     * it; the rest start disabled and are switched on in Settings > App icons.
     */
    public static final List<Section> ALL = Collections.unmodifiableList(Arrays.asList(
            new Section("bible", "Bible", "/bible", true),
            new Section("cameras", "Cameras", "/cameras", true),
            new Section("music", "Music", "/media", true),
            new Section("weather", "Weather", "/weather", true),
            new Section("notes", "Notes", "/notes", true),
            new Section("calendar", "Calendar", "/calendar", true),
            new Section("family", "Family", "/family", true),
            new Section("games", "Games", "/family?tab=games", true),
            new Section("lists", "Lists", "/lists", false),
            new Section("recipes", "Recipes", "/recipes", false),
            new Section("health", "Health", "/health", false),
            new Section("wander", "Wander", "/wander", false),
            new Section("garden", "Garden", "/garden", false),
            new Section("remote", "Remote", "/remote", false),
            new Section("workspaces", "Workspaces", "/workspaces", false)
    ));

    private AppSections() {}

    public static Section byId(String id) {
        if (id == null || id.isEmpty()) return null;
        for (Section section : ALL) {
            if (section.id.equals(id)) return section;
        }
        return null;
    }

    /** The ids that are in the drawer when the app is installed. */
    public static List<String> defaultEnabledIds() {
        List<String> ids = new ArrayList<>();
        for (Section section : ALL) {
            if (section.defaultEnabled) ids.add(section.id);
        }
        return ids;
    }

    /**
     * The page a started component asks for. Empty for MainActivity itself (an
     * ordinary open), the section's route for a known alias, and "/" for an
     * alias this build does not know, so an old or new launcher entry still
     * opens the app instead of a blank screen.
     */
    public static String routeForComponent(String className) {
        if (className == null || className.isEmpty() || MAIN_ACTIVITY.equals(className)) return "";
        for (Section section : ALL) {
            if (section.aliasName().equals(className)) return section.route;
        }
        return "/";
    }
}
