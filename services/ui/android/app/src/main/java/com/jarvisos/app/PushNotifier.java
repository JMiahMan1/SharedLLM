package com.jarvisos.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationChannelGroup;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.service.notification.StatusBarNotification;
import androidx.core.app.NotificationCompat;
import androidx.core.app.Person;
import androidx.core.app.RemoteInput;
import androidx.core.content.LocusIdCompat;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * Turns Jarvis notices into Android notifications: one channel per category
 * ({@link PushCategories}), a tag replaces the notification with that tag,
 * {@code data.url} opens that page in the app, and actions become buttons
 * (view opens a page, callback and reply go through {@link PushActionReceiver}).
 *
 * Chat messages are grouped per conversation in a MessagingStyle notification
 * with inline reply, and cleared when the conversation is opened in the app.
 */
public final class PushNotifier {
    /** Jarvis's own status bar icon, for the background notices; each notice
     *  category has its own in {@link PushCategories}. */
    static final int STATUS_ICON = R.drawable.mi_bolt;

    /** A tapped notification carries the page to open (MainActivity reads it). */
    public static final String EXTRA_OPEN_PATH = "jarvis_open_path";

    private static final String GROUP_CHAT = "com.jarvisos.app.FAMILY_CHAT";
    private static final int SUMMARY_NOTIFICATION_ID = 0x10C2;
    private static final int MAX_LINES = 6;

    /** The conversation open on screen, so it does not buzz while being read. */
    static volatile String activeToken = null;
    static volatile boolean appVisible = false;

    /** One line of a conversation; a null sender is the person themselves. */
    static final class Line {
        final String sender;
        final CharSequence text;
        final long when;

        Line(String sender, CharSequence text, long when) {
            this.sender = sender;
            this.text = text;
            this.when = when;
        }
    }

    /** Recent lines per conversation, so a burst reads as one notification. */
    private static final Map<String, ArrayDeque<Line>> conversations = new HashMap<>();
    /** The latest notice per conversation, to rebuild it after an inline reply. */
    private static final Map<String, PushNotice> latest = new HashMap<>();
    private static volatile boolean channelsReady = false;

    private PushNotifier() {}

    static void show(Context context, PushNotice n) {
        ensureChannels(context);
        NotificationManager nm = context.getSystemService(NotificationManager.class);
        if (nm == null) return;
        if (!shouldPostForFlavor(context, n.category, n.path)) return;
        String token = n.chatToken();
        if (token != null && n.privateChat && !n.preview && n.messageId > 0
                && PrivatePreviewPlugin.enabled(context, token)) {
            // Message text in notifications is on for this chat on this phone: open the
            // message here, off the caller's thread. Any failure keeps the content-free notice.
            final Context app = context.getApplicationContext();
            new Thread(() -> {
                String text = PrivatePreviewPlugin.preview(app, token, n.messageId);
                showChat(app, nm, text == null ? n : n.withPreview(text), token);
            }, "private-preview").start();
            return;
        }
        if (token != null) {
            showChat(context, nm, n, token);
            return;
        }
        int id = n.notificationId();
        String section = NotificationSections.shortcutId(n.path);
        NotificationCompat.Builder b = new NotificationCompat.Builder(
                context, PushCategories.channelId(n.category, n.priority))
                .setSmallIcon(PushCategories.icon(n.category, n.priority))
                .setContentTitle(n.title)
                .setContentText(n.body)
                .setStyle(new NotificationCompat.BigTextStyle().bigText(n.body))
                .setPriority(PushCategories.compatPriority(n.priority))
                .setCategory(androidCategory(n.category, n.priority))
                .setAutoCancel(true)
                .setShowWhen(true)
                .setContentIntent(openIntent(context, n.path.isEmpty() ? "/" : n.path, id));
        boolean isCall = PushCategories.CALL.equals(n.category) && !PushCategories.PRIVATE_REMINDER.equals(n.kind);
        if (isCall) {
            b.setFullScreenIntent(openIntent(context, n.path.isEmpty() ? "/" : n.path, id), true);
            b.setVisibility(NotificationCompat.VISIBILITY_PUBLIC);
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
                b.setSound(callSound(context)).setVibrate(PushCategories.CALL_VIBRATION);
            }
        }
        if (PushCategories.silent(n.priority)) b.setSilent(true);
        if (PushCategories.NUDGE.equals(n.category) && !PushCategories.PRIVATE_REMINDER.equals(n.kind)) {
            // Before Android 8 the sound and vibration go on the notification itself.
            b.setSound(nudgeSound(context)).setVibrate(PushCategories.NUDGE_VIBRATION);
            // Jarvis on screen: the page shows its own nudge as well.
            PushPlugin.nudged(n.title, n.body, n.path, n.kind);
        }
        addActions(context, b, n.actions, n, id, null);
        post(context, nm, id, b, section);
    }

    private static void showChat(Context context, NotificationManager nm, PushNotice n, String token) {
        if (appVisible && token.equals(activeToken)) return;  // being read right now
        List<Line> recent;
        synchronized (conversations) {
            recent = remember(token, new Line(n.title, n.body, System.currentTimeMillis()));
            latest.put(token, n);
        }
        post(context, nm, PushNotice.chatNotificationId(token),
                chat(context, n, token, recent, false), NotificationSections.familyShortcutId());
        post(context, nm, SUMMARY_NOTIFICATION_ID, new NotificationCompat.Builder(
                context, PushCategories.channelId(PushCategories.CHAT, n.priority))
                .setSmallIcon(PushCategories.icon(PushCategories.CHAT, n.priority))
                .setContentTitle("Family chat")
                .setGroup(GROUP_CHAT)
                .setGroupSummary(true)
                .setAutoCancel(true)
                .setContentIntent(openIntent(context, "/family", SUMMARY_NOTIFICATION_ID)),
                NotificationSections.familyShortcutId());
    }

    private static List<Line> remember(String token, Line line) {
        ArrayDeque<Line> lines = conversations.get(token);
        if (lines == null) {
            lines = new ArrayDeque<>();
            conversations.put(token, lines);
        }
        lines.addLast(line);
        while (lines.size() > MAX_LINES) lines.removeFirst();
        return new ArrayList<>(lines);
    }

    /** Visible to the unit test: a chat stays a MessagingStyle conversation, never a section one. */
    static NotificationCompat.Builder chat(
            Context context, PushNotice n, String token, List<Line> recent, boolean quiet) {
        int id = PushNotice.chatNotificationId(token);
        NotificationCompat.MessagingStyle style = new NotificationCompat.MessagingStyle(
                new Person.Builder().setName("You").build());
        for (Line line : recent) {
            style.addMessage(line.text, line.when,
                    line.sender == null ? (Person) null : new Person.Builder().setName(line.sender).build());
        }
        CharSequence last = recent.isEmpty() ? n.body : recent.get(recent.size() - 1).text;
        NotificationCompat.Builder b = new NotificationCompat.Builder(
                context, PushCategories.channelId(PushCategories.CHAT, n.priority))
                .setSmallIcon(PushCategories.icon(PushCategories.CHAT, n.priority))
                .setContentTitle(n.title)
                .setContentText(last)
                .setStyle(style)
                .setCategory(NotificationCompat.CATEGORY_MESSAGE)
                .setPriority(PushCategories.compatPriority(Math.max(n.priority, 4)))
                .setAutoCancel(true)
                .setGroup(GROUP_CHAT)
                .setNumber(recent.size())
                .setContentIntent(openIntent(context, n.path.isEmpty() ? "/family?chat=" + token : n.path, id));
        if (n.privateChat) {
            // Nothing from a private chat on the lock screen: there it reads "New private message".
            b.setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
                .setPublicVersion(new NotificationCompat.Builder(
                        context, PushCategories.channelId(PushCategories.CHAT, n.priority))
                        .setSmallIcon(PushCategories.icon(PushCategories.CHAT, n.priority))
                        .setContentTitle("Private chat")
                        .setContentText("New private message")
                        .setCategory(NotificationCompat.CATEGORY_MESSAGE)
                        .build());
        }
        if (quiet) b.setSilent(true);
        addActions(context, b, n.actions, n, id, token);
        return b;
    }

    /** The conversation is being read: clear what was announced for it. */
    static void conversationOpened(Context context, String token) {
        activeToken = token;
        if (token == null) return;
        synchronized (conversations) {
            conversations.remove(token);
            latest.remove(token);
        }
        NotificationManager nm = context.getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(PushNotice.chatNotificationId(token));
    }

    private static void addActions(Context context, NotificationCompat.Builder b, List<PushNotice.Action> actions,
                                   PushNotice n, int id, String chatToken) {
        for (int i = 0; i < actions.size(); i++) {
            PushNotice.Action a = actions.get(i);
            if (a.isView()) {
                PendingIntent pi = a.isExternal()
                        ? browserIntent(context, a.url, id + i + 1)
                        : openIntent(context, a.url, id + i + 1);
                b.addAction(new NotificationCompat.Action.Builder(0, a.label, pi).build());
                continue;
            }
            Intent intent = PushActionReceiver.intent(context, a, n, id, i, chatToken);
            if (a.isReply()) {
                // RemoteInput fills the reply into the intent, so it must stay mutable.
                int flags = PendingIntent.FLAG_UPDATE_CURRENT
                        | (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S ? PendingIntent.FLAG_MUTABLE : 0);
                PendingIntent pi = PendingIntent.getBroadcast(context, id, intent, flags);
                RemoteInput input = new RemoteInput.Builder(PushActionReceiver.KEY_REPLY)
                        .setLabel(a.label)
                        .build();
                b.addAction(new NotificationCompat.Action.Builder(R.drawable.mi_chat, a.label, pi)
                        .addRemoteInput(input)
                        .setSemanticAction(NotificationCompat.Action.SEMANTIC_ACTION_REPLY)
                        .setShowsUserInterface(false)
                        .build());
            } else {
                PendingIntent pi = PendingIntent.getBroadcast(context, id, intent,
                        PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
                b.addAction(new NotificationCompat.Action.Builder(0, a.label, pi)
                        .setShowsUserInterface(false)
                        .build());
            }
        }
    }

    /**
     * A callback or reply button finished. Android shows a spinner on a reply
     * until the notification is posted again, so every outcome updates it: a
     * chat gets the reply as the person's own line, another notice says the
     * reply was sent, a plain callback that worked clears the notice, and a
     * failure says so and stays.
     */
    static void actionFinished(Context context, Intent intent, boolean ok, CharSequence reply) {
        NotificationManager nm = context.getSystemService(NotificationManager.class);
        if (nm == null) return;
        int id = intent.getIntExtra(PushActionReceiver.EXTRA_NOTIFICATION_ID, 0);
        String token = intent.getStringExtra(PushActionReceiver.EXTRA_CHAT_TOKEN);
        boolean isReply = intent.getBooleanExtra(PushActionReceiver.EXTRA_IS_REPLY, false);
        String category = intent.getStringExtra(PushActionReceiver.EXTRA_CATEGORY);
        String path = intent.getStringExtra(PushActionReceiver.EXTRA_PATH);
        if (!shouldPostForFlavor(context, category, path)) return;
        if (token != null && !token.isEmpty()) {
            PushNotice n;
            List<Line> recent;
            synchronized (conversations) {
                n = latest.get(token);
                CharSequence text = reply == null ? "" : reply;
                if (!ok) text = "Not sent: " + text;
                recent = remember(token, new Line(null, text, System.currentTimeMillis()));
            }
            if (n == null) {
                n = PushNotice.plain("", intent.getStringExtra(PushActionReceiver.EXTRA_TITLE), "");
            }
            post(context, nm, id, chat(context, n, token, recent, true),
                    NotificationSections.familyShortcutId());
            return;
        }
        if (ok && !isReply) {
            nm.cancel(id);
            return;
        }
        String title = intent.getStringExtra(PushActionReceiver.EXTRA_TITLE);
        String text = ok
                ? "You replied: " + reply
                : "Could not reach Jarvis. Tap to open the app.";
        String section = NotificationSections.shortcutId(path);
        post(context, nm, id, new NotificationCompat.Builder(context, PushCategories.channelId(category, 3))
                .setSmallIcon(PushCategories.icon(category, 3))
                .setContentTitle(title == null || title.isEmpty() ? "Jarvis" : title)
                .setContentText(text)
                .setStyle(new NotificationCompat.BigTextStyle().bigText(text))
                .setSilent(true)
                .setAutoCancel(true)
                .setContentIntent(openIntent(context, path == null || path.isEmpty() ? "/" : path, id)),
                section);
    }

    /**
     * Post a notice with its section's shortcut id, so a launcher that badges
     * a shortcut badges only that app icon.
     */
    static void post(Context context, NotificationManager nm, int id, NotificationCompat.Builder b,
                     String section) {
        if (section != null) {
            b.setShortcutId(section);
            b.setLocusId(new LocusIdCompat(section));
        }
        Notification notification = b.build();
        if (section != null) NotificationShortcuts.publish(context, section);
        nm.notify(id, notification);
    }

    /** Opens a page of the app, as a notification tap or a view button. */
    static PendingIntent openIntent(Context context, String path, int requestCode) {
        Intent intent = new Intent(context, MainActivity.class)
                .setAction(Intent.ACTION_VIEW)
                // A distinct data URI per target, so PendingIntents for two
                // pages are never merged into one.
                .setData(Uri.parse("jarvis://open" + path))
                .putExtra(EXTRA_OPEN_PATH, path)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE;
        return PendingIntent.getActivity(context, requestCode, intent, flags);
    }

    /** Opens a web page from a view button (SOS directions) in the browser. */
    static PendingIntent browserIntent(Context context, String url, int requestCode) {
        Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(url))
                .addCategory(Intent.CATEGORY_BROWSABLE)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE;
        return PendingIntent.getActivity(context, requestCode, intent, flags);
    }

    /** One channel per category, grouped as in Settings; earlier builds' channels removed. */
    static void ensureChannels(Context context) {
        if (channelsReady || Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return;
        NotificationManager nm = context.getSystemService(NotificationManager.class);
        if (nm == null) return;
        for (String retired : PushCategories.RETIRED_CHANNELS) {
            if (nm.getNotificationChannel(retired) != null) nm.deleteNotificationChannel(retired);
        }
        nm.createNotificationChannelGroups(Arrays.asList(
                new NotificationChannelGroup(PushCategories.GROUP_FAMILY, "Family"),
                new NotificationChannelGroup(PushCategories.GROUP_REMINDERS, "Reminders"),
                new NotificationChannelGroup(PushCategories.GROUP_HOME, "Home and system")));
        List<NotificationChannel> channels = new ArrayList<>();
        for (PushCategories.Category c : PushCategories.ALL) {
            // Creating an existing channel only refreshes its name and
            // description; what the person changed in Android stays.
            NotificationChannel ch = new NotificationChannel(c.channelId(), c.name, importance(c.importance));
            ch.setDescription(c.description);
            if (PushCategories.NUDGE.equals(c.id)) {
                // A new channel id, so its sound and vibration apply (Android fixes
                // them when a channel is first made).
                ch.setSound(nudgeSound(context), new android.media.AudioAttributes.Builder()
                        .setUsage(android.media.AudioAttributes.USAGE_NOTIFICATION)
                        .setContentType(android.media.AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .build());
                ch.enableVibration(true);
                ch.setVibrationPattern(PushCategories.NUDGE_VIBRATION);
            }
            if (PushCategories.CALL.equals(c.id)) {
                ch.setSound(callSound(context), new android.media.AudioAttributes.Builder()
                        .setUsage(android.media.AudioAttributes.USAGE_NOTIFICATION_RINGTONE)
                        .setContentType(android.media.AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .build());
                ch.enableVibration(true);
                ch.setVibrationPattern(PushCategories.CALL_VIBRATION);
                ch.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
            }
            if (c.group != null) ch.setGroup(c.group);
            channels.add(ch);
        }
        nm.createNotificationChannels(channels);
        channelsReady = true;
    }

    static android.net.Uri nudgeSound(Context context) {
        return android.net.Uri.parse("android.resource://" + context.getPackageName() + "/" + R.raw.jarvis_nudge);
    }

    static Uri callSound(Context context) {
        return Uri.parse("android.resource://" + context.getPackageName() + "/" + R.raw.jarvis_call_ring);
    }

    /** Tell the server this device declined a ringing call (best effort). */
    static void declineCall(Context context, String room) {
        if (room == null || room.isEmpty()) return;
        final Context app = context.getApplicationContext();
        new Thread(() -> {
            try {
                PushGateway.post(app, "/api/communication/calls/" + Uri.encode(room) + "/decline", new org.json.JSONObject());
            } catch (Exception e) {
                android.util.Log.w("PushNotifier", "call decline failed: " + e.getMessage());
            }
        }, "call-decline").start();
    }

    private static int importance(int level) {
        if (level >= PushCategories.POP_UP) return NotificationManager.IMPORTANCE_HIGH;
        if (level <= PushCategories.QUIET) return NotificationManager.IMPORTANCE_LOW;
        return NotificationManager.IMPORTANCE_DEFAULT;
    }

    private static String androidCategory(String category, int priority) {
        if (PushNotice.clampPriority(priority) >= 5) return NotificationCompat.CATEGORY_ALARM;
        switch (category == null ? "" : category) {
            case "call":
                return NotificationCompat.CATEGORY_CALL;
            case "timers":
                return NotificationCompat.CATEGORY_ALARM;
            case "calendar":
                return NotificationCompat.CATEGORY_EVENT;
            case "leave_by":
            case "bible":
                return NotificationCompat.CATEGORY_REMINDER;
            case "admin":
            case "app_updates":
            case "jobs":
            case "reports":
                return NotificationCompat.CATEGORY_STATUS;
            default:
                return null;
        }
    }


    static boolean shouldPostForFlavor(Context context, String category, String path) {
        String flavor = readAppFlavor(context);
        boolean bibleInstalled = isPackageInstalled(context, NotificationFlavorFilter.BIBLE_COMPANION_PACKAGE);
        return NotificationFlavorFilter.shouldPost(flavor, category, path, bibleInstalled);
    }

    /** Reads the build-time jarvis_app_flavor resource. Missing or blank is a
     *  configuration error: fail loudly rather than posting unrestricted
     *  notifications on a flavor that must scope them. */
    static String readAppFlavor(Context context) {
        String flavor;
        try {
            flavor = context.getString(R.string.jarvis_app_flavor);
        } catch (Exception e) {
            throw new IllegalStateException(
                "jarvis_app_flavor resource is unreadable; add values/strings.xml for this flavor build", e);
        }
        if (flavor == null || flavor.trim().isEmpty()) {
            throw new IllegalStateException(
                "jarvis_app_flavor resource is missing or empty; add values/strings.xml for this flavor build");
        }
        return flavor.trim().toLowerCase();
    }

    static boolean isPackageInstalled(Context context, String packageName) {
        try {
            return context.getPackageManager().getLaunchIntentForPackage(packageName) != null;
        } catch (Exception ignored) {
            return false;
        }
    }
    /**
     * Removes every Jarvis notice on show (another person signed in on this
     * phone). Only the push channels are touched; the background and media
     * notices stay.
     */
    static void clearAll(Context context) {
        clearConversations();
        NotificationManager nm = context.getSystemService(NotificationManager.class);
        if (nm == null) return;
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
            // No channels to tell them apart; foreground services' notices survive cancelAll.
            nm.cancelAll();
            return;
        }
        for (StatusBarNotification sbn : nm.getActiveNotifications()) {
            if (PushCategories.isPushChannel(sbn.getNotification().getChannelId())) {
                nm.cancel(sbn.getTag(), sbn.getId());
            }
        }
    }

    /** Nothing left to show once signed out. */
    static void clearConversations() {
        synchronized (conversations) {
            conversations.clear();
            latest.clear();
        }
    }
}
