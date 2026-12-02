package com.jarvisos.app;

import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;

/**
 * A Jarvis notice was dismissed. Give its section or game icon one unread
 * back, so the 1x1 widgets and the next badge agree with the notification
 * shade.
 *
 * <p>The tap and the dismiss both clear the count, so opening a section
 * clears it at once rather than waiting for the notice to be swiped away.
 */
public class SectionBadgeReceiver extends BroadcastReceiver {
    static final String ACTION_DISMISS = "com.jarvisos.app.SECTION_NOTICE_DISMISSED";
    static final String EXTRA_KEY = "notification_key";

    static PendingIntent intent(Context context, String notificationKey) {
        Intent intent = new Intent(context, SectionBadgeReceiver.class)
                .setAction(ACTION_DISMISS)
                .setData(Uri.parse("jarvis-section://dismiss/" + Uri.encode(notificationKey)))
                .putExtra(EXTRA_KEY, notificationKey);
        return PendingIntent.getBroadcast(context, ("d:" + notificationKey).hashCode(), intent,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null || !ACTION_DISMISS.equals(intent.getAction())) return;
        UnreadStore.dismiss(context.getApplicationContext(), intent.getStringExtra(EXTRA_KEY));
    }
}
