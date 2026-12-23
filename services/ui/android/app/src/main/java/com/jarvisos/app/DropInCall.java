package com.jarvisos.app;
import android.Manifest;
import android.os.Build;
import android.media.AudioAttributes;

import android.app.KeyguardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.PixelFormat;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.media.ToneGenerator;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.provider.Settings;
import android.util.Log;
import android.view.View;
import android.view.WindowManager;

/**
 * Family Drop In while the app is in the background or the screen is off.
 *
 * <p>A ring arrives as a "call" notice on {@link PushService}. When the person lets the caller drop in
 * (their list, on the server) and this device's drop-in switch is on, the device answers it by itself,
 * like a walkie-talkie: the web app joins the SharedLLM CallHub room over WebRTC ({@link DropInPlugin}),
 * and {@link DropInService} holds a microphone foreground service so the microphone keeps working with
 * the screen off or another app open.
 *
 * <p>Calling is between Jarvis users over the SharedLLM services, never over a phone line, so nothing
 * here touches Android's telephony or Telecom, and no phone permission is needed: phones, tablets and
 * desktops all answer the same way. Anyone who cannot be answered by itself (Drop In switched off here,
 * or an unlocked device whose app is closed and may not display over other apps) gets the ordinary
 * "X is calling" notice instead, so nothing barges in.
 */
final class DropInCall {
    private static final String TAG = "DropInCall";
    static final String EXTRA_ROOM = "jarvis_drop_in_room";
    static final String EXTRA_NAME = "jarvis_drop_in_name";
    static final String EXTRA_DROP_IN = "jarvis_drop_in";

    /**
     * This device answers drop-ins by itself: on unless switched off. The web
     * app copies the server's per-device switch here (lib/callSettings.ts),
     * so a parent's change on a child's phone holds in the background too.
     */
    static boolean enabled(Context context) {
        SharedPreferences cap = context.getSharedPreferences("CapacitorStorage", Context.MODE_PRIVATE);
        return !"0".equals(cap.getString("jarvis_drop_in_device", null));
    }

    /**
     * The ring lets this person's devices answer by themselves: the person
     * (or a parent) put the caller on their drop-in list. The server marks
     * it in the notice's link ({@code &drop_in=1}); any other ring just rings.
     */
    static boolean allowedByRing(PushNotice notice) {
        if (notice == null || notice.path == null) return false;
        return "1".equals(Uri.parse("jarvis://open" + notice.path).getQueryParameter("drop_in"));
    }

    /** The room a call notice rings, from its {@code /family?tab=calls&answer=<room>} link. */
    static String roomOf(PushNotice notice) {
        if (notice == null || !"call".equals(notice.category) || notice.path == null) return null;
        String room = Uri.parse("jarvis://open" + notice.path).getQueryParameter("answer");
        return room != null && room.matches("[A-Za-z0-9_-]{1,64}") ? room : null;
    }

    /** How long a Drop In taken by itself may take to really connect before it rings instead. */
    static final long CONNECT_WITHIN_MS = 15_000;
    private static final long DROP_IN_ALERT_MS = 1200;
    /** How long a Drop In waits for the call page to reach the foreground before answering anyway. */
    private static final long FOREGROUND_WAIT_MS = 5_000;
    /** How often that wait looks for the app to be in the foreground. */
    private static final long FOREGROUND_POLL_MS = 250;
    /** The room the app said it is in (DropInPlugin.joined); null when none. */
    static volatile String joinedRoom;
    /** The room this device is answering as a Drop In (safety net target). */
    static volatile String answeringRoom;
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static Runnable pendingSafetyRing;

    private static void cancelSafetyRing() {
        Runnable pending = pendingSafetyRing;
        pendingSafetyRing = null;
        if (pending != null) MAIN.removeCallbacks(pending);
    }

    /** Runs the pending safety-ring task now (rings the call) if one exists. */
    private static void runSafetyRingNow() {
        Runnable task = pendingSafetyRing;
        cancelSafetyRing();
        if (task != null) task.run();
    }

    /**
     * Take a Drop In by itself, or ring it - never neither.
     *
     * <p>A ring the caller may drop in with ({@code drop_in=1}) on a device with Drop In on joins by
     * itself: a Drop In left over from before (the app was closed, so it cannot still be in it) is ended
     * first, then the web app joins the SharedLLM CallHub room over WebRTC after the pre-drop-in alert.
     * Anything that would stop it connecting by itself makes it ring as an ordinary call instead: Drop In
     * switched off here, the microphone permission not granted, an unlocked device whose app is closed and
     * may not open over other apps (Android would only show a notification), or a join the app has not
     * confirmed within {@link #CONNECT_WITHIN_MS}.
     * True when it took the call (the ringing notice is then not shown now). Every outcome is reported
     * to the server (DropInReport), so the gateway's log says what the device did and why.
     */
    static boolean maybeAutoJoin(Context context, PushNotice notice) {
        String room = roomOf(notice);
        if (room == null || !allowedByRing(notice)) return false; // not a Drop In: an ordinary call rings
        if (!enabled(context)) {
            DropInReport.send(context, room, "rang", "Drop In is switched off on this device");
            return false;
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M
                && context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            // The one permission a Drop In lives on is not granted: answering by itself could only open a
            // call the device cannot speak into, and Android refuses the microphone service without it.
            // Ring instead: opening the app asks for the microphone (DropInPlugin), and the next ring
            // then answers by itself.
            DropInReport.send(context, room, "rang",
                    "RECORD_AUDIO is not granted, so this device cannot answer by itself");
            return false;
        }
        boolean appRunning = DropInPlugin.hasWebView();
        if (!appRunning && !isLocked(context) && !canOpenOverOtherApps(context)) {
            // The one case Android leaves no way to answer: the setup step (Drop In settings) was never
            // finished. Ringing beats a call that cannot connect.
            DropInReport.send(context, room, "rang",
                    "Drop In setup unfinished: Jarvis may not display over other apps, the device is unlocked and Jarvis is closed");
            return false;
        }
        if (room.equals(joinedRoom) && appRunning) return true; // already in this one
        if (joinedRoom != null) {
            Log.i(TAG, "ending a Drop In left over from before to take " + room);
            end(context);
        }
        joinedRoom = null;
        answeringRoom = room;
        String name = notice.title == null ? "Family call" : notice.title;
        String how = "sharedllm";
        join(context, room, name);
        Log.i(TAG, "dropping in to " + room + " over SharedLLM");
        DropInReport.send(context, room, "answering", how);
        ringUnlessJoined(context.getApplicationContext(), notice, room);
        return true;
    }

    /** The safety net: a Drop In the app has not confirmed joining in time ends and rings instead. */
    private static void ringUnlessJoined(Context context, PushNotice notice, String room) {
        cancelSafetyRing();
        Runnable task = () -> {
            pendingSafetyRing = null;
            if (room.equals(joinedRoom)) return;
            Log.w(TAG, "Drop In " + room + " did not connect by itself; ringing instead");
            end(context);
            try {
                PushNotifier.show(context, notice);
            } catch (Exception e) {
                Log.w(TAG, "could not ring: " + e.getMessage());
            }
            DropInReport.send(context, room, "rang", "did not connect by itself within "
                    + (CONNECT_WITHIN_MS / 1000) + " s");
        };
        pendingSafetyRing = task;
        MAIN.postDelayed(task, CONNECT_WITHIN_MS);
    }

    /** The app is in the Drop In (DropInPlugin.joined). */
    static void markJoined(Context context, String room, String name) {
        if (room == null) return;
        joinedRoom = room; // every call counts as "in a call", also an ordinary one
        if (!room.equals(answeringRoom)) return;
        cancelSafetyRing();
        if (name != null && !name.isEmpty()) {
            DropInService.postOngoingNotification(context.getApplicationContext(), room, name);
        }
    }

    private static boolean isLocked(Context context) {
        KeyguardManager keyguard = context.getSystemService(KeyguardManager.class);
        return keyguard != null && keyguard.isKeyguardLocked();
    }

    /** The Drop In sound: one short ding as the call connects (the only sound a Drop In makes). */
    static void ding() {
        try {
            ToneGenerator tone = new ToneGenerator(AudioManager.STREAM_NOTIFICATION, 90);
            tone.startTone(ToneGenerator.TONE_PROP_BEEP2, 350);
            new Handler(Looper.getMainLooper()).postDelayed(tone::release, 600);
        } catch (Exception e) {
            Log.w(TAG, "no ding: " + e.getMessage());
        }
    }

    /**
     * Whether Jarvis may open the call while another app is on screen: Android lets an app start its own
     * screen from the background only with "Display over other apps". Without it an unlocked device shows
     * the call as a notification to tap (a locked one still opens it over the lock screen).
     */
    static boolean canOpenOverOtherApps(Context context) {
        return Settings.canDrawOverlays(context);
    }

    /** Join the SharedLLM CallHub room in the WebView, after the pre-drop-in alert. */
    static void join(Context context, String room, String name) {
        Context app = context.getApplicationContext();
        playDropInAlert(app);
        new Handler(Looper.getMainLooper()).postDelayed(() -> joinNow(app, room, name), DROP_IN_ALERT_MS);
    }

    private static void joinNow(Context context, String room, String name) {
        if (!room.equals(answeringRoom)) return; // declined or ended during the alert
        if (PushNotifier.appVisible) {
            answerNow(context, room, name);
            return;
        }
        // Android refuses a microphone/phone-call foreground service started while the
        // app is in the background (Android 14+/target 36 reports the refusal as
        // microphone_refused / SecurityException), and a call answered without the
        // service loses its microphone as soon as the screen goes off. Post a
        // full-screen incoming-call intent notification to bring the Activity up
        // (works on a locked screen), then answer only once the Activity is really
        // in front so mic/camera capture starts in the foreground.
        DropInService.postIncomingNotification(context.getApplicationContext(), room, name);
        openCallPage(context.getApplicationContext(), room);
        awaitForegroundThenAnswer(context.getApplicationContext(), room, name, 0);
    }

    /** Answer now: start the microphone service, then the running WebView (or the opened page). */
    private static void answerNow(Context context, String room, String name) {
        DropInService.start(context, room, name);
        if (DropInPlugin.join(room, name)) return;
        // No WebView running: open the call page (over the lock screen, or over another app).
        openCallPage(context.getApplicationContext(), room);
    }

    /**
     * Wait for the call page to reach the foreground, then answer. Starting a
     * microphone/phone-call foreground service from the background is refused on
     * Android 14+/target 36 (the SecurityException reported as microphone_refused),
     * so we only start capture once the Activity is actually in front. If the page
     * never comes up (e.g. "Display over other apps" not granted on an unlocked
     * device), we do NOT start the FGS in the background: run the safety net now so
     * the call rings as an ordinary call and the incoming notification is cleared.
     */
    private static void awaitForegroundThenAnswer(Context context, String room, String name, long waitedMs) {
        DropInForegroundRules.Action action = DropInForegroundRules.decide(
                room.equals(answeringRoom), PushNotifier.appVisible, waitedMs, FOREGROUND_WAIT_MS);
        if (action == DropInForegroundRules.Action.STOP) return;
        if (action == DropInForegroundRules.Action.ANSWER_NOW) {
            answerNow(context, room, name);
            return;
        }
        if (action == DropInForegroundRules.Action.RING_NOW) {
            // Foreground never arrived; starting a mic/phone-call FGS here would be
            // refused by Android. Run the safety net now so the call rings as an
            // ordinary call (and its notification is cleared) instead of stranding it.
            Log.w(TAG, "call page did not reach foreground for " + room + "; ringing now");
            DropInReport.send(context, room, "foreground_not_reached",
                    "call page did not reach foreground within " + FOREGROUND_WAIT_MS
                            + " ms; ringing the call instead");
            runSafetyRingNow();
            return;
        }
        new Handler(Looper.getMainLooper()).postDelayed(
                () -> awaitForegroundThenAnswer(context, room, name, waitedMs + FOREGROUND_POLL_MS),
                FOREGROUND_POLL_MS);
    }

    /** Distinctive pre-drop-in alert: sound and vibration before the microphone opens. */
    static void playDropInAlert(Context context) {
        try {
            Vibrator vibrator = (Vibrator) context.getSystemService(Context.VIBRATOR_SERVICE);
            if (vibrator != null) {
                long[] pattern = {0, 320, 120, 320, 120, 520};
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    vibrator.vibrate(VibrationEffect.createWaveform(pattern, -1));
                } else {
                    vibrator.vibrate(pattern, -1);
                }
            }
        } catch (Exception e) {
            Log.w(TAG, "no drop-in vibration: " + e.getMessage());
        }
        try {
            MediaPlayer player = MediaPlayer.create(context, R.raw.jarvis_drop_in_alert);
            if (player != null) {
                player.setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .build());
                player.setOnCompletionListener(MediaPlayer::release);
                player.start();
                return;
            }
        } catch (Exception e) {
            Log.w(TAG, "no drop-in alert sound: " + e.getMessage());
        }
        ding();
    }

    /**
     * Open the call page from the background. Android lets an app do that only while it shows a window
     * over other apps (Android 15 and later require the window to be visible, not just the permission),
     * so with "Display over other apps" a one-pixel, untouchable overlay is shown for the moment of the
     * start and then removed. A locked device opens it over the lock screen either way (the ongoing call
     * notification's full-screen intent, and MainActivity's show-when-locked for a Drop In).
     */
    private static void openCallPage(Context context, String room) {
        Intent intent = openIntent(context, room).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        Handler main = new Handler(Looper.getMainLooper());
        main.post(() -> {
            WindowManager windows = context.getSystemService(WindowManager.class);
            View overlay = null;
            if (windows != null && canOpenOverOtherApps(context)) {
                try {
                    overlay = new View(context);
                    WindowManager.LayoutParams lp = new WindowManager.LayoutParams(1, 1,
                            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                                    | WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
                                    | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
                            PixelFormat.TRANSLUCENT);
                    windows.addView(overlay, lp);
                } catch (Exception e) {
                    Log.w(TAG, "could not show the overlay that lets the call open: " + e.getMessage());
                    overlay = null;
                }
            }
            try {
                context.startActivity(intent);
            } catch (Exception e) {
                Log.w(TAG, "could not open the call page: " + e.getMessage());
            }
            View shown = overlay;
            if (shown != null) {
                main.postDelayed(() -> {
                    try {
                        windows.removeView(shown);
                    } catch (Exception ignored) {
                        // Already gone.
                    }
                }, 3000);
            }
        });
    }

    static Intent openIntent(Context context, String room) {
        String path = "/family?tab=calls&answer=" + room;
        return new Intent(context, MainActivity.class)
                .setAction(Intent.ACTION_VIEW)
                .setData(Uri.parse("jarvis://open" + path))
                .putExtra(PushNotifier.EXTRA_OPEN_PATH, path)
                .putExtra(EXTRA_DROP_IN, true)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
    }

    /** The call is over (hung up here, in the app, or from the notification). */
    static void end(Context context) {
        joinedRoom = null;
        answeringRoom = null;
        cancelSafetyRing();
        DropInService.stop(context);
        // Also clears the incoming-call full-screen notification if it was posted
        // without the FGS being started (foreground never arrived).
        DropInService.cancelIncomingNotification(context);
    }

    /** Hang up from the notification: leave the room, then end the call. */
    static void hangUp(Context context) {
        DropInPlugin.hangUp();
        end(context);
    }

    static boolean isActive() {
        return joinedRoom != null;
    }
}
