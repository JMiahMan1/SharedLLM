package com.jarvisos.app;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.text.format.DateFormat;
import android.view.Gravity;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.util.Date;

/**
 * The page a ringing alarm opens over the lock screen: the time, the alarm's name, and
 * Stop, Snooze and +1 min, usable without unlocking. It only shows {@link AlarmRings}'
 * current ring; the sound belongs to {@link LocalAlarmRingService}. Leaving the page is
 * not an answer, and nothing on it opens the rest of the app.
 */
public class AlarmRingActivity extends Activity {
    private static AlarmRingActivity shown;
    /** The ring this page was last opened for from the app, so going back does not reopen it. */
    private static String openedFor = "";

    private TextView clock;
    private TextView title;
    private Button snooze;
    private String key = "";

    static Intent intent(Context context) {
        return new Intent(context, AlarmRingActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_USER_ACTION);
    }

    /** Jarvis was opened while something rings: show its Stop button first, once per ring. */
    static void openIfRinging(Activity from) {
        AlarmRings.Ring ring = AlarmRings.current(from);
        if (ring == null || ring.key.equals(openedFor)) return;
        openedFor = ring.key;
        from.startActivity(intent(from));
    }

    /** What rings has changed: show the next one, or close. Main thread only. */
    static void update() {
        if (shown != null) shown.bind();
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) {
            setShowWhenLocked(true);
            setTurnScreenOn(true);
        } else {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED
                    | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON);
        }
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        setContentView(page());
        shown = this;
        bind();
    }

    @Override
    protected void onResume() {
        super.onResume();
        bind();
    }

    @Override
    protected void onDestroy() {
        if (shown == this) shown = null;
        super.onDestroy();
    }

    private void bind() {
        AlarmRings.Ring ring = AlarmRings.current(this);
        if (ring == null) {
            finish();
            return;
        }
        key = ring.key;
        openedFor = ring.key;
        clock.setText(DateFormat.getTimeFormat(this).format(new Date()));
        title.setText(ring.title.isEmpty() ? (ring.isAlarm() ? "Alarm" : "Timer") : ring.title);
        snooze.setText("Snooze " + ring.snoozeMinutes + " min");
    }

    private LinearLayout page() {
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setGravity(Gravity.CENTER);
        page.setBackgroundColor(Color.BLACK);
        page.setPadding(dp(24), dp(32), dp(24), dp(32));
        clock = text(64);
        title = text(26);
        title.setMaxLines(3);
        page.addView(clock);
        page.addView(title);
        // Stop is the largest target: it is pressed half asleep.
        page.addView(button("Stop", 28, 0xFFC62828, 112, AlarmRings.STOP));
        snooze = button("", 22, 0xFF1565C0, 80, AlarmRings.SNOOZE);
        page.addView(snooze);
        page.addView(button("+1 min", 18, 0xFF37474F, 60, AlarmRings.ADD_MINUTE));
        return page;
    }

    private TextView text(int sp) {
        TextView v = new TextView(this);
        v.setTextColor(Color.WHITE);
        v.setTextSize(sp);
        v.setGravity(Gravity.CENTER);
        return v;
    }

    private Button button(String label, int sp, int color, int heightDp, String action) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(sp);
        b.setTextColor(Color.WHITE);
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(color);
        shape.setCornerRadius(dp(28));
        b.setBackground(shape);
        LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        size.topMargin = dp(20);
        b.setMinHeight(dp(heightDp));
        b.setLayoutParams(size);
        b.setTag(action);
        b.setOnClickListener(v -> AlarmRings.answer(this, key, action));
        return b;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
