package com.jarvisos.app;

import java.util.Arrays;
import java.util.Collections;
import java.util.List;

/**
 * The notice categories from docs/PUSH.md and the Android channel each one
 * uses, so people can tune every kind of notice in the system settings as
 * well as in Jarvis's own Settings.
 *
 * Free of Android imports so the mapping runs in plain JVM tests;
 * {@link PushNotifier} turns these into NotificationChannels.
 */
final class PushCategories {
    static final String CHAT = "chat";
    static final String GENERAL = "general";
    static final String URGENT = "urgent";
    /** Encouraging notices for family game nights, high scores and rematches. */
    static final String GAMES = "games";
    /** A parent nudged the other in their private chat: its own sound and heartbeat vibration. */
    static final String NUDGE = "nudge";
    /**
     * A private chat reply reminder (kind): an ordinary chat notice, never the nudge's sound,
     * vibration or full-screen card, whatever category it arrives with.
     */
    static final String PRIVATE_REMINDER = "private_reminder";
    /** Two quick pulses, a pause, two more: a heartbeat, unlike any other notice. */
    static final long[] NUDGE_VIBRATION = {0, 120, 90, 120, 450, 120, 90, 120};
    static final long[] CALL_VIBRATION = {0, 500, 250, 500, 250, 500, 700, 500, 250, 500, 250, 500};
    static final String CALL = "call";

    static final String CHANNEL_PREFIX = "jarvis_";

    /** Channel importance, mapped onto NotificationManager's levels by the notifier. */
    static final int QUIET = 2;
    static final int NORMAL = 3;
    static final int POP_UP = 4;

    static final String GROUP_FAMILY = "family";
    static final String GROUP_REMINDERS = "reminders";
    static final String GROUP_HOME = "home_and_system";

    static final class Category {
        final String id;
        final String name;
        final String description;
        final int importance;
        final String group;
        /** Status bar icon: one filled Material style for every category. */
        final int icon;

        Category(String id, String name, String description, int importance, String group, int icon) {
            this.id = id;
            this.icon = icon;
            this.name = name;
            this.description = description;
            this.importance = importance;
            this.group = group;
        }

        String channelId() {
            if (CALL.equals(id)) return CHANNEL_PREFIX + "call_v2";
            return CHANNEL_PREFIX + id;
        }
    }

    static final List<Category> ALL = Collections.unmodifiableList(Arrays.asList(
        new Category(CHAT, "Family chat",
            "New messages and Jarvis answers in your conversations.", POP_UP, GROUP_FAMILY, R.drawable.mi_chat),
        new Category(NUDGE, "Nudges",
            "When the other parent nudges you in your private chat.", POP_UP, GROUP_FAMILY, R.drawable.mi_favorite),
        new Category(CALL, "Family calls",
            "When somebody starts a family call.", POP_UP, GROUP_FAMILY, R.drawable.mi_call),
        new Category(GAMES, "Family games",
            "Encouraging notices for family game nights, high scores and rematches.", NORMAL, GROUP_FAMILY,
            R.drawable.mi_gamepad),
        new Category("family_presence", "Arrivals and departures",
            "When family arrive at or leave a saved place.", NORMAL, GROUP_FAMILY, R.drawable.mi_place),
        new Category("family_safety", "Family safety",
            "Low battery, school arrivals, long stops somewhere unknown and On my way.",
            POP_UP, GROUP_FAMILY, R.drawable.mi_shield),
        new Category("guardian_apps", "Guardian apps",
            "New apps needing approval and flagged apps on children's devices.",
            POP_UP, GROUP_FAMILY, R.drawable.mi_grid),
        new Category("health", "Health and fitness",
            "Step goals reached and your weekly summary.", QUIET, GROUP_FAMILY, R.drawable.mi_steps),
        new Category("leave_by", "Time to leave",
            "When to head out to reach your next event on time.", POP_UP, GROUP_REMINDERS, R.drawable.mi_car),
        new Category("calendar", "Calendar reminders",
            "Before events on your calendars.", NORMAL, GROUP_REMINDERS, R.drawable.mi_event),
        new Category("timers", "Timers and alarms",
            "When a timer or alarm goes off.", POP_UP, GROUP_REMINDERS, R.drawable.mi_timer),
        new Category("bible", "Bible reading",
            "Reminders for your reading plan.", NORMAL, GROUP_REMINDERS, R.drawable.mi_bookmark),
        new Category("home", "Home",
            "Doorbell, motion while away, doors, the garage, laundry and leaks.", NORMAL, GROUP_HOME, R.drawable.mi_home),
        new Category("weather", "Weather",
            "Storms, heavy rain, snow, freezes, heat, wind, the morning outlook and your household's reminders.",
            NORMAL, GROUP_REMINDERS, R.drawable.mi_drop),
        new Category("weather_warning", "Weather warnings",
            "Official severe weather warnings for your home area.", POP_UP, GROUP_REMINDERS, R.drawable.mi_security),
        new Category("memories", "Memories",
            "In the morning, when there are photos from this day in earlier years.", QUIET, GROUP_REMINDERS,
            R.drawable.mi_camera),
        new Category("garden", "Garden",
            "Morning digest of plants needing watering and care.", NORMAL, GROUP_REMINDERS,
            R.drawable.mi_light_mode),
        new Category("reports", "Reports",
            "When a scheduled report is ready.", QUIET, GROUP_HOME, R.drawable.mi_description),
        new Category("jobs", "Finished jobs",
            "Songs, pictures and audiobooks that are ready.", QUIET, GROUP_HOME, R.drawable.mi_star),
        new Category("raven", "Raven missions",
            "Missions that finished or need your approval.", NORMAL, GROUP_HOME, R.drawable.mi_flag),
        new Category("app_updates", "App updates",
            "A new version of the Jarvis app is ready to install.", QUIET, GROUP_HOME, R.drawable.mi_download),
        new Category("admin", "System alerts",
            "Services down or back, error spikes, deploys, backups and disk space.", NORMAL, GROUP_HOME, R.drawable.mi_settings),
        new Category(GENERAL, "Other notices",
            "Anything from Jarvis that has no category of its own.", NORMAL, GROUP_HOME, R.drawable.mi_bolt),
        new Category(URGENT, "Urgent alerts",
            "SOS from family and emergencies such as a water leak.", POP_UP, null, R.drawable.mi_warning)
    ));

    /** Channel ids of earlier builds, replaced by the per-category channels. */
    static final List<String> RETIRED_CHANNELS = Collections.unmodifiableList(
        Arrays.asList("family_chat", "family_notices", "jarvis_call"));

    private PushCategories() {}

    /** The category with this id; unknown ids fall back to "Other notices". */
    static Category forId(String id) {
        Category general = null;
        for (Category c : ALL) {
            if (c.id.equals(id)) return c;
            if (GENERAL.equals(c.id)) general = c;
        }
        return general;
    }

    /** The status bar icon for a notice: urgent ones (priority 5) get the warning
     *  sign whatever their category, like their channel. */
    static int icon(String category, int priority) {
        if (PushNotice.clampPriority(priority) >= 5) return forId(URGENT).icon;
        return forId(category).icon;
    }

    /** A channel Jarvis notices are posted on (not the background or media one). */
    static boolean isPushChannel(String channelId) {
        return channelId != null && channelId.startsWith(CHANNEL_PREFIX);
    }

    /** Urgent notices (priority 5: SOS, leaks) share one channel that always pops up. */
    static String channelId(String category, int priority) {
        if (PushNotice.clampPriority(priority) >= 5) return CHANNEL_PREFIX + URGENT;
        return forId(category).channelId();
    }

    /** ntfy's 1..5 onto NotificationCompat's PRIORITY_MIN (-2) .. PRIORITY_MAX (2). */
    static int compatPriority(int priority) {
        return PushNotice.clampPriority(priority) - 3;
    }

    /** Priority 1 and 2 arrive without sound or vibration whatever the channel. */
    static boolean silent(int priority) {
        return PushNotice.clampPriority(priority) <= 2;
    }
}
