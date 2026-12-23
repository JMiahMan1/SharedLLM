package com.jarvisos.app;
import android.Manifest;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.util.Log;
import androidx.core.app.NotificationCompat;
import androidx.core.app.Person;

/**
 * The ongoing notification and foreground service of a family drop-in
 * ({@link DropInCall}). Its microphone type is what keeps the WebView's
 * SharedLLM/WebRTC microphone and speaker working while the screen is off or
 * another app is open. No telephony or Telecom is involved: the call itself is
 * a SharedLLM CallHub room, so this needs only RECORD_AUDIO. Hang up leaves the
 * call.
 */
public class DropInService extends Service {
    private static final String TAG = "DropInService";
    private static final int NOTIFICATION_ID = 0x0D1C;
    private static final String ACTION_HANGUP = "hangup";
    private static final String ACTION_DECLINE = "decline";

    static void start(Context context, String room, String name) {
        Intent intent = new Intent(context, DropInService.class)
                .putExtra(DropInCall.EXTRA_ROOM, room)
                .putExtra(DropInCall.EXTRA_NAME, name);
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent);
            } else {
                context.startService(intent);
            }
        } catch (Exception e) {
            Log.w(TAG, "could not start: " + e.getMessage());
            DropInReport.send(context, room, "start_refused", e.getClass().getSimpleName() + (e.getMessage() == null ? "" : ": " + e.getMessage()));
        }
    }

    /**
     * Posts the incoming call notification with a full-screen intent so Android
     * can bring the call Activity to the foreground (locked screen / background)
     * WITHOUT starting a microphone/phone-call foreground service. The FGS is
     * only started once the Activity is actually in front (see DropInCall), which
     * avoids the Android 14+/target-36 SecurityException from starting a mic/call
     * FGS in the background.
     */
    static void postIncomingNotification(Context context, String room, String name) {
        try {
            NotificationManager nm = context.getSystemService(NotificationManager.class);
            if (nm == null) return;
            nm.notify(NOTIFICATION_ID, buildIncoming(context, room, name == null ? "Family call" : name));
        } catch (Exception e) {
            Log.w(TAG, "could not post incoming call notification: " + e.getMessage());
        }
    }

    static void cancelIncomingNotification(Context context) {
        try {
            NotificationManager nm = context.getSystemService(NotificationManager.class);
            if (nm != null) nm.cancel(NOTIFICATION_ID);
        } catch (Exception ignored) {
        }
    }

    /**
     * Updates the notification to the ongoing call style once the call is connected
     * (microphone is live). Called from the web app when the call connects.
     */
    static void postOngoingNotification(Context context, String room, String name) {
        try {
            NotificationManager nm = context.getSystemService(NotificationManager.class);
            if (nm == null) return;
            nm.notify(NOTIFICATION_ID, buildOngoing(context, room, name == null ? "Family call" : name));
        } catch (Exception e) {
            Log.w(TAG, "could not post ongoing call notification: " + e.getMessage());
        }
    }

    static void stop(Context context) {
        try {
            context.stopService(new Intent(context, DropInService.class));
        } catch (Exception ignored) {
            // Not running.
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_HANGUP.equals(intent.getAction())) {
            DropInCall.hangUp(this);
            stopSelf();
            return START_NOT_STICKY;
        }
        if (intent != null && ACTION_DECLINE.equals(intent.getAction())) {
            String room = intent.getStringExtra(DropInCall.EXTRA_ROOM);
            if (room != null) {
                PushNotifier.declineCall(this, room);
                DropInCall.end(this);
                DropInReport.send(this, room, "declined", "declined from notification");
            }
            stopSelf();
            return START_NOT_STICKY;
        }
        String room = intent == null ? null : intent.getStringExtra(DropInCall.EXTRA_ROOM);
        String name = intent == null ? null : intent.getStringExtra(DropInCall.EXTRA_NAME);
        if (room == null) {
            stopSelf();
            return START_NOT_STICKY;
        }
        Notification notification = buildConnecting(this, room, name == null ? "Family call" : name);
        boolean canRecord = Build.VERSION.SDK_INT < Build.VERSION_CODES.M
                || checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
        if (!canRecord) {
            // Without the microphone the drop-in cannot answer by itself: say so instead of starting
            // a service Android would refuse, so the server's log explains the missed call.
            DropInReport.send(this, room, "microphone_permission_missing",
                    "RECORD_AUDIO is not granted; the call page needs microphone permission to answer by itself.");
            stopSelf();
            return START_NOT_STICKY;
        }
        try {
            if (Build.VERSION.SDK_INT >= 34) {
                // phoneCall is the target-36-compliant type for a self-managed
                // incoming call; microphone covers WebRTC audio capture. The
                // Activity is brought to the foreground before this starts.
                startForeground(NOTIFICATION_ID, notification,
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_PHONE_CALL
                                | ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
            } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
            } else {
                startForeground(NOTIFICATION_ID, notification);
            }
        } catch (Exception e) {
            // Refused (Android would not let a call/microphone service start):
            // the call can still go ahead while the app is on screen, but not
            // behind a locked screen. Reported so a dropped Drop In is explained.
            Log.w(TAG, "foreground refused: " + e.getMessage());
            DropInReport.send(this, room, "foreground_service_refused",
                    e.getClass().getSimpleName() + (e.getMessage() == null ? "" : ": " + e.getMessage()));
        }
        return START_NOT_STICKY;
    }

    /** Incoming call notification: shows "X is calling" with answer/decline actions. */
    private static Notification buildIncoming(Context context, String room, String name) {
        PendingIntent open = PendingIntent.getActivity(context, NOTIFICATION_ID,
                DropInCall.openIntent(context, room),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        // Answer opens the call page; the page joins the room (no trampoline/service).
        PendingIntent answer = PendingIntent.getActivity(context, NOTIFICATION_ID + 1,
                DropInCall.openIntent(context, room),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        PendingIntent decline = PendingIntent.getService(context, NOTIFICATION_ID,
                new Intent(context, DropInService.class)
                        .setAction(ACTION_DECLINE)
                        .putExtra(DropInCall.EXTRA_ROOM, room),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Person caller = new Person.Builder().setName(name).setImportant(true).build();

        NotificationCompat.Builder builder = new NotificationCompat.Builder(context, PushCategories.channelId("call", 4))
                .setSmallIcon(PushCategories.icon("call", 4))
                .setContentTitle(name)
                .setContentText("is calling")
                .setCategory(NotificationCompat.CATEGORY_CALL)
                .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setFullScreenIntent(open, true)
                .setContentIntent(open)
                .addAction(new NotificationCompat.Action.Builder(
                        android.R.drawable.sym_action_call, "Answer", answer).build())
                .addAction(new NotificationCompat.Action.Builder(
                        android.R.drawable.ic_menu_close_clear_cancel, "Decline", decline).build());

        // Use CallStyle.forIncomingCall on API 31+ for proper incoming call UI.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            builder.setStyle(NotificationCompat.CallStyle.forIncomingCall(caller, answer, decline));
        } else {
            // Fallback for older API: use a big picture style with the caller's name.
            builder.setStyle(new NotificationCompat.BigTextStyle()
                    .bigText(name + " is calling")
                    .setSummaryText("Incoming call"));
        }
        return builder.build();
    }

    /** Connecting notification: shown while the drop-in is still joining. */
    private static Notification buildConnecting(Context context, String room, String name) {
        PendingIntent open = PendingIntent.getActivity(context, NOTIFICATION_ID,
                DropInCall.openIntent(context, room),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        PendingIntent hangup = PendingIntent.getService(context, NOTIFICATION_ID,
                new Intent(context, DropInService.class).setAction(ACTION_HANGUP),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Person caller = new Person.Builder().setName(name).setImportant(true).build();
        return new NotificationCompat.Builder(context, PushCategories.channelId("call", 4))
                .setSmallIcon(PushCategories.icon("call", 4))
                .setContentTitle(name)
                .setContentText("Connecting to " + name)
                .setStyle(NotificationCompat.CallStyle.forOngoingCall(caller, hangup))
                .setCategory(NotificationCompat.CATEGORY_CALL)
                .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setContentIntent(open)
                .setFullScreenIntent(open, true)
                .build();
    }

    /** Ongoing call notification: shows "Drop In: you're live" with hangup action. */
    private static Notification buildOngoing(Context context, String room, String name) {
        PendingIntent open = PendingIntent.getActivity(context, NOTIFICATION_ID,
                DropInCall.openIntent(context, room),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        PendingIntent hangup = PendingIntent.getService(context, NOTIFICATION_ID,
                new Intent(context, DropInService.class).setAction(ACTION_HANGUP),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Person caller = new Person.Builder().setName(name).setImportant(true).build();
        return new NotificationCompat.Builder(context, PushCategories.channelId("call", 4))
                .setSmallIcon(PushCategories.icon("call", 4))
                .setContentTitle(name)
                .setContentText("Drop In: you're live")
                .setStyle(NotificationCompat.CallStyle.forOngoingCall(caller, hangup))
                .setCategory(NotificationCompat.CATEGORY_CALL)
                .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setContentIntent(open)
                // Opens the call page over the lock screen when the app
                // could not be brought up directly.
                .setFullScreenIntent(open, true)
                .build();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
