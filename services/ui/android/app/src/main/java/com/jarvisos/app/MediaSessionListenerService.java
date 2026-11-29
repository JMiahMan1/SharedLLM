package com.jarvisos.app;

import android.app.Notification;
import android.content.ComponentName;
import android.content.Context;
import android.media.MediaMetadata;
import android.media.session.MediaController;
import android.media.session.MediaSessionManager;
import android.media.session.PlaybackState;
import android.os.Bundle;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;

import com.getcapacitor.JSObject;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Grants Jarvis access to active media sessions ({@link MediaSessionPlugin}),
 * and, because Android keeps a notification listener running whether or not
 * the app is open, collects two things for the activity feed:
 *
 * <ul>
 * <li>on a protected child's phone with content monitoring on, incoming chat
 *     and social notifications ({@link SocialNotificationMonitor}), so content
 *     monitoring and the weekly recap cover Snapchat, Instagram, Discord,
 *     WhatsApp and other messaging apps alongside SMS;</li>
 * <li>what other apps start playing (YouTube, Spotify, podcasts), once per
 *     title while it plays. The WebView used to poll for this only while
 *     Jarvis was open.</li>
 * </ul>
 *
 * Both go through {@link ActivityOutbox}, so nothing is lost while offline.
 */
public class MediaSessionListenerService extends NotificationListenerService {

    private final Map<String, Long> recentNotifications = new LinkedHashMap<>();

    private MediaSessionManager sessionManager;
    private MediaSessionManager.OnActiveSessionsChangedListener sessionsListener;
    private final Map<MediaController, MediaController.Callback> callbacks = new HashMap<>();
    /** Titles reported as playing; one leaves when it stops, so a replay is reported again. */
    private final Set<String> playingKeys = new HashSet<>();

    @Override
    public void onListenerConnected() {
        super.onListenerConnected();
        // Android binds this listener whatever the app does, so it is the one
        // part that survives a sign-out, a reboot or an update: it puts the
        // collecting workers back (a no-op when they are scheduled or no one
        // is signed in) and collects calls and texts once now.
        BackgroundWork.ensureScheduled(this);
        BackgroundWork.collectCommsSoon(this);
        try {
            sessionManager = (MediaSessionManager) getSystemService(Context.MEDIA_SESSION_SERVICE);
            ComponentName me = new ComponentName(this, MediaSessionListenerService.class);
            sessionsListener = this::watch;
            sessionManager.addOnActiveSessionsChangedListener(sessionsListener, me);
            watch(sessionManager.getActiveSessions(me));
        } catch (Exception e) {
            // Access withdrawn between connecting and asking: nothing to watch.
            sessionManager = null;
        }
    }

    @Override
    public void onListenerDisconnected() {
        if (sessionManager != null && sessionsListener != null) {
            try {
                sessionManager.removeOnActiveSessionsChangedListener(sessionsListener);
            } catch (Exception ignored) {
                // Already gone with the connection.
            }
        }
        watch(null);
        super.onListenerDisconnected();
    }

    /** Follow exactly these sessions' playback (and stop following the rest). */
    private void watch(List<MediaController> controllers) {
        for (Map.Entry<MediaController, MediaController.Callback> e : callbacks.entrySet()) {
            e.getKey().unregisterCallback(e.getValue());
        }
        callbacks.clear();
        if (controllers == null) return;
        for (MediaController controller : new ArrayList<>(controllers)) {
            MediaController.Callback cb = new MediaController.Callback() {
                @Override
                public void onPlaybackStateChanged(PlaybackState state) {
                    noticePlayback(controller);
                    // A locked app that goes back to playing is stopped at
                    // once, not at the guard's next minute.
                    GuardService.onMediaSessionChanged();
                }

                @Override
                public void onMetadataChanged(MediaMetadata metadata) {
                    noticePlayback(controller);
                    GuardService.onMediaSessionChanged();
                }
            };
            controller.registerCallback(cb);
            callbacks.put(controller, cb);
            noticePlayback(controller);
        }
    }

    /** Report a title once when it starts playing; forget it when it stops. */
    private void noticePlayback(MediaController controller) {
        JSObject session = MediaSessionPlugin.readSession(controller);
        if (session == null) return;
        String app = session.optString("app", "");
        if ("com.jarvisos.app".equals(app)) return; // Jarvis's own player reports itself
        String key = app + "|" + session.optString("title", "");
        if (!session.optBoolean("playing", false)) {
            playingKeys.remove(key);
            return;
        }
        if (!playingKeys.add(key)) return;
        try {
            JSONObject detail = new JSONObject()
                .put("app", app)
                .put("artist", session.optString("artist", ""))
                .put("album", session.optString("album", ""))
                .put("playing", true)
                .put("source", "external");
            JSONObject body = new JSONObject()
                .put("feature", "media")
                .put("event", "play")
                .put("item", session.optString("title", ""))
                .put("detail", detail);
            ActivityOutbox.add(this, body);
        } catch (Exception ignored) {
            // A play that cannot be described is not reported.
        }
    }

    /**
     * A messaging app's notification: held so a chat message (RCS), which no
     * other app can read from the message store, is still logged as a
     * received text (ChatMessageLog). Only with the same permission plain
     * texts need, and never the person's own replies.
     */
    private void noteChatMessage(StatusBarNotification sbn, Notification n, Bundle extras) {
        if (checkSelfPermission(android.Manifest.permission.READ_SMS) != android.content.pm.PackageManager.PERMISSION_GRANTED) return;
        if (sbn.isOngoing() || (n.flags & Notification.FLAG_GROUP_SUMMARY) != 0) return;
        String sender = null;
        String text = null;
        android.os.Parcelable[] messages = extras.getParcelableArray(Notification.EXTRA_MESSAGES);
        if (messages != null && messages.length > 0 && messages[messages.length - 1] instanceof Bundle) {
            Bundle last = (Bundle) messages[messages.length - 1];
            CharSequence t = last.getCharSequence("text");
            CharSequence s = last.getCharSequence("sender");
            if (s == null && last.get("sender_person") instanceof android.app.Person) {
                s = ((android.app.Person) last.get("sender_person")).getName();
            }
            // No sender in a conversation is the phone's own reply.
            if (s == null || s.length() == 0) return;
            sender = s.toString();
            text = t == null ? null : t.toString();
        } else {
            CharSequence title = extras.getCharSequence(Notification.EXTRA_TITLE);
            CharSequence body = extras.getCharSequence(Notification.EXTRA_BIG_TEXT);
            if (body == null || body.length() == 0) body = extras.getCharSequence(Notification.EXTRA_TEXT);
            sender = title == null ? "" : title.toString();
            text = body == null ? null : body.toString();
        }
        long at = sbn.getPostTime() > 0 ? sbn.getPostTime() : System.currentTimeMillis();
        ChatMessageLog.add(this, sender, text, at);
    }

    /**
     * What a messaging notification can say about the message it shows: the app,
     * the conversation, who sent it, when, and its words. A picture or a voice
     * note arrives with a caption that often carries the meaning, and a scan
     * without it asks the model to guess.
     */
    private JSONObject notificationMeta(StatusBarNotification sbn, Bundle extras) {
        JSONObject meta = new JSONObject();
        try {
            String pkg = sbn.getPackageName();
            meta.put("source", "notification");
            meta.put("direction", "in");
            meta.put("package", pkg == null ? "" : pkg);
            CharSequence app = null;
            try {
                app = getPackageManager().getApplicationLabel(getPackageManager().getApplicationInfo(pkg, 0));
            } catch (Exception ignored) {
                // An uninstalled or hidden package still has a name below.
            }
            meta.put("app", app == null ? (pkg == null ? "" : pkg) : app.toString());
            CharSequence conversation = extras.getCharSequence(Notification.EXTRA_CONVERSATION_TITLE);
            if (conversation == null || conversation.length() == 0) {
                conversation = extras.getCharSequence(Notification.EXTRA_TITLE);
            }
            if (conversation != null && conversation.length() > 0) meta.put("conversation", conversation.toString());
            meta.put("sent_at", sbn.getPostTime() > 0 ? sbn.getPostTime() : System.currentTimeMillis());
            android.os.Parcelable[] messages = extras.getParcelableArray(Notification.EXTRA_MESSAGES);
            if (messages != null && messages.length > 0 && messages[messages.length - 1] instanceof Bundle) {
                Bundle last = (Bundle) messages[messages.length - 1];
                CharSequence sender = last.getCharSequence("sender");
                if (sender == null && last.get("sender_person") instanceof android.app.Person) {
                    sender = ((android.app.Person) last.get("sender_person")).getName();
                }
                if (sender != null && sender.length() > 0) meta.put("contact", sender.toString());
                CharSequence text = last.getCharSequence("text");
                if (text != null && text.length() > 0) {
                    String words = text.toString();
                    meta.put("message_text", words.length() > 500 ? words.substring(0, 500) : words);
                }
            } else {
                CharSequence body = extras.getCharSequence(Notification.EXTRA_BIG_TEXT);
                if (body == null || body.length() == 0) body = extras.getCharSequence(Notification.EXTRA_TEXT);
                if (body != null && body.length() > 0) {
                    String words = body.toString();
                    meta.put("message_text", words.length() > 500 ? words.substring(0, 500) : words);
                }
            }
            // One notification, one scan: an update re-posts the same message.
            meta.put("message_key", "notif:" + pkg + ":" + (conversation == null ? "" : conversation)
                    + ":" + meta.optLong("sent_at"));
        } catch (Exception ignored) {
            // No context is better than a broken listener.
        }
        return meta;
    }

    @Override
    public void onNotificationPosted(StatusBarNotification sbn) {
        if (sbn == null) return;
        Notification n = sbn.getNotification();
        if (n == null) return;
        Bundle extras = n.extras;
        if (extras == null) return;

        // A chat image, or a recorded voice message, the app put on its
        // notification is readable here even though its conversation is private
        // (a photo message, never the outgoing side of an end-to-end chat).
        // Cheap no-op otherwise.
        if (extras.containsKey(Notification.EXTRA_MESSAGES)) {
            JSONObject notifMeta = notificationMeta(sbn, extras);
            PhotoScan.scanNotification(this, extras, notifMeta);
            AudioMessageScan.scanNotification(this, extras, notifMeta);
        }

        String pkg = sbn.getPackageName();
        // A text or a call just came in: collect calls and texts now (at most
        // every 30 s, one run at a time). The periodic worker stays the
        // backstop for anything that brings no notification.
        BackgroundWork.ensureScheduledHourly(this);
        if (isCommsSource(pkg)) BackgroundWork.collectCommsSoon(this);
        if (ChatMessageLog.MESSAGING_APPS.contains(pkg)) {
            noteChatMessage(sbn, n, extras);
            return;  // texts are logged from the message store, not as "social"
        }
        boolean conversation = extras.containsKey(Notification.EXTRA_MESSAGES)
                || "android.app.Notification$MessagingStyle".equals(extras.getString(Notification.EXTRA_TEMPLATE));
        if (!SocialNotificationMonitor.isSocial(pkg, n.category, conversation)) return;
        boolean ongoing = sbn.isOngoing() || (n.flags & Notification.FLAG_ONGOING_EVENT) != 0;
        boolean groupSummary = (n.flags & Notification.FLAG_GROUP_SUMMARY) != 0;
        CharSequence titleSeq = extras.getCharSequence(Notification.EXTRA_CONVERSATION_TITLE);
        if (titleSeq == null || titleSeq.length() == 0) {
            titleSeq = extras.getCharSequence(Notification.EXTRA_TITLE);
        }
        CharSequence textSeq = extras.getCharSequence(Notification.EXTRA_BIG_TEXT);
        if (textSeq == null || textSeq.length() == 0) {
            textSeq = extras.getCharSequence(Notification.EXTRA_TEXT);
        }

        SocialNotificationMonitor.Record record;
        synchronized (recentNotifications) {
            record = SocialNotificationMonitor.extract(
                    GuardApi.isProtected(this),
                    GuardApi.monitoringMode(this),
                    pkg,
                    ongoing,
                    groupSummary,
                    n.category,
                    titleSeq == null ? "" : titleSeq.toString(),
                    textSeq == null ? "" : textSeq.toString(),
                    recentNotifications,
                    System.currentTimeMillis());
        }
        if (record != null) {
            String label = UnifiedPushDistributor.label(this, record.pkg);
            long postedAt = sbn.getPostTime() > 0 ? sbn.getPostTime() : System.currentTimeMillis();
            GuardApi.reportSocialNotification(this, record.pkg, label, record.sender, record.body, postedAt);
        }
    }

    /**
     * A call that ended takes its ongoing notification away, and the call log
     * has the call only then: collect once more.
     */
    @Override
    public void onNotificationRemoved(StatusBarNotification sbn) {
        if (sbn != null && isCommsSource(sbn.getPackageName())) BackgroundWork.collectCommsSoon(this);
    }

    /** The default SMS app, the default dialer, or a known messaging app. */
    private boolean isCommsSource(String pkg) {
        String sms = null;
        String dialer = null;
        try {
            sms = android.provider.Telephony.Sms.getDefaultSmsPackage(this);
        } catch (Exception ignored) {
            // A tablet without telephony has none.
        }
        try {
            android.telecom.TelecomManager telecom = getSystemService(android.telecom.TelecomManager.class);
            if (telecom != null) dialer = telecom.getDefaultDialerPackage();
        } catch (Exception ignored) {
            // No telecom service: no dialer.
        }
        return CollectRules.isCommsSource(pkg, sms, dialer, ChatMessageLog.MESSAGING_APPS);
    }
}
