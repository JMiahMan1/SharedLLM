package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import android.app.Notification;
import android.content.Context;
import android.content.Intent;
import android.view.View;
import android.widget.TextView;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.android.controller.ActivityController;

/**
 * An alarm on this phone from its moment to its answer: it rings once, can be stopped from
 * the lock screen, the notification or another device, and stays stopped.
 */
@RunWith(RobolectricTestRunner.class)
public class AlarmRingsTest {

    private final Context context = RuntimeEnvironment.getApplication();
    private final long now = System.currentTimeMillis();
    /** As the server writes a moment: microseconds and an offset. */
    private final String today = Instant.ofEpochMilli(now - 1000).toString().replace("Z", "+00:00");
    private final String tomorrow = Instant.ofEpochMilli(now + 86_400_000L).toString();

    private String record(String id, String at, String status, int version, boolean repeats) throws Exception {
        return new JSONObject().put("timer_id", id).put("type", "alarm").put("title", "Wake up")
                .put("expires_at", at).put("status", status).put("version", version)
                .put("recurrence", repeats ? "weekdays" : JSONObject.NULL)
                .put("target_devices", new JSONArray().put("phone")).put("scope", "user")
                .put("rings_phone", true).put("snooze_minutes", 7).toString();
    }

    private void fire(String id) {
        new LocalTimerReceiver().onReceive(context, new Intent(LocalTimerAlarms.ACTION_FIRE)
                .putExtra(LocalTimerAlarms.EXTRA_TIMER_ID, id));
    }

    private void ring(String id, boolean repeats) throws Exception {
        assertTrue(LocalTimerStore.apply(context, record(id, today, "active", 1, repeats)));
        fire(id);
        assertNotNull(AlarmRings.current(context));
    }

    private AlarmRings.Ring notice(String id, String at) {
        return new AlarmRings.Ring(id, at, id, at, "Wake up", "alarm", 7, new JSONObject(), now);
    }

    private JSONArray waiting() throws Exception {
        return new JSONArray(context.getSharedPreferences(LocalTimerStore.PREFS, Context.MODE_PRIVATE)
                .getString("timer_pending_sync", "[]"));
    }

    private String status(String id) {
        return LocalTimerRules.parseStored(LocalTimerStore.get(context, id)).status;
    }

    @Test
    public void ringsOnlineTooAndTheServersNoticeAddsNoSecondRing() throws Exception {
        LocalTimerStore.markServerReachable(context);
        ring("a", false);
        assertTrue(AlarmRings.offer(context, notice("a", today)));
        assertEquals(1, AlarmRings.count(context));
        fire("a");
        assertEquals(1, AlarmRings.count(context));
    }

    @Test
    public void stopTellsTheServerWhichRingAndLateNoticesStayQuiet() throws Exception {
        ring("a", true);
        AlarmRings.answer(context, AlarmRings.current(context).key, AlarmRings.STOP);
        assertNull(AlarmRings.current(context));
        JSONObject sent = waiting().getJSONObject(0);
        assertEquals("timer_stop", sent.getString("callback"));
        assertEquals("a", sent.getJSONObject("params").getString("id"));
        assertEquals(today, sent.getJSONObject("params").getString("occurrence"));
        assertFalse(AlarmRings.offer(context, notice("a", today)));
        assertNull(AlarmRings.current(context));
    }

    @Test
    public void tomorrowsAlarmStillRingsAfterTodaysStop() throws Exception {
        ring("a", true);
        // The server names the next morning while today's alarm is still ringing.
        assertTrue(LocalTimerStore.apply(context, record("a", tomorrow, "active", 2, true)));
        assertNotNull(AlarmRings.current(context));
        AlarmRings.answer(context, AlarmRings.current(context).key, AlarmRings.STOP);
        assertEquals(today, waiting().getJSONObject(0).getJSONObject("params").getString("occurrence"));
        assertEquals("a", LocalTimerRules.plan(LocalTimerStore.recordsJson(context), now).armIds.get(0));
        assertTrue(AlarmRings.offer(context, notice("a", tomorrow)));
    }

    @Test
    public void aRingEndsWhenItIsStoppedOnAnotherDeviceAndOnlyThatOne() throws Exception {
        ring("a", true);
        AlarmRings.endedElsewhere(context, "a", tomorrow);
        assertNotNull(AlarmRings.current(context));
        AlarmRings.endedElsewhere(context, "a", today);
        assertNull(AlarmRings.current(context));
        assertEquals("nothing to tell the server", 0, waiting().length());
    }

    @Test
    public void stoppedElsewhereBeforeItRangHereNeverRings() throws Exception {
        LocalTimerStore.apply(context, record("a", today, "active", 1, false));
        AlarmRings.endedElsewhere(context, "a", today);
        fire("a");
        assertNull(AlarmRings.current(context));
    }

    @Test
    public void twoAlarmsRingOneAfterTheOther() throws Exception {
        ring("a", false);
        ring("b", false);
        String first = AlarmRings.current(context).key;
        AlarmRings.answer(context, first, AlarmRings.STOP);
        assertEquals("b", AlarmRings.current(context).timerId);
        // The first one's button, pressed again, does not answer the second.
        AlarmRings.answer(context, first, AlarmRings.STOP);
        assertEquals("b", AlarmRings.current(context).timerId);
    }

    @Test
    public void snoozeRingsAgainOfflineAndTheServersTimerReplacesIt() throws Exception {
        ring("a", true);
        AlarmRings.answer(context, AlarmRings.current(context).key, AlarmRings.SNOOZE);
        String copy = LocalTimerStore.againId("a");
        long due = LocalTimerRules.parse(LocalTimerStore.get(context, copy)).dueMs();
        assertTrue(Math.abs(due - now - 7 * 60_000L) < 20_000L);
        JSONObject params = waiting().getJSONObject(0).getJSONObject("params");
        assertEquals("a", params.getString("again_of"));
        assertEquals(today, params.getString("occurrence"));
        assertEquals("Wake up", params.getString("title"));
        assertEquals("phone", params.getJSONArray("target_devices").getString(0));

        List<String> sent = new ArrayList<>();
        LocalTimerStore.retryPendingSync(context, (c, callback, p) -> sent.add(callback));
        assertEquals(List.of("timer_snooze"), sent);
        assertEquals(0, waiting().length());
        assertEquals(LocalTimerRules.STATUS_FIRED, status(copy));
    }

    @Test
    public void aSnoozedCopyIsStoppedAsTheServersOwnAlarm() throws Exception {
        ring("a", true);
        AlarmRings.answer(context, AlarmRings.current(context).key, AlarmRings.ADD_MINUTE);
        fire(LocalTimerStore.againId("a"));
        assertEquals("a", AlarmRings.current(context).timerId);
        AlarmRings.answer(context, AlarmRings.current(context).key, AlarmRings.STOP);
        // The snooze that was never sent must not start a timer on the server now.
        assertEquals(1, waiting().length());
        assertEquals("timer_stop", waiting().getJSONObject(0).getString("callback"));
        assertEquals(today, waiting().getJSONObject(0).getJSONObject("params").getString("occurrence"));
    }

    @Test
    public void aLateSnoozeAsksForTheTimeLeftOrOnlyStops() throws Exception {
        ring("a", false);
        AlarmRings.answer(context, AlarmRings.current(context).key, AlarmRings.SNOOZE);
        JSONObject item = waiting().getJSONObject(0);
        JSONObject later = LocalTimerStore.dueNow(item, System.currentTimeMillis() + 5 * 60_000L);
        assertEquals(2, later.getJSONObject("params").getInt("snooze_minutes"));
        JSONObject over = LocalTimerStore.dueNow(item, System.currentTimeMillis() + 8 * 60_000L);
        assertEquals("timer_stop", over.getString("callback"));
        assertEquals("a", over.getJSONObject("params").getString("id"));
        assertFalse(over.has("source_timer_id"));
    }

    @Test
    public void deletingOrPausingATimerEndsItsRing() throws Exception {
        for (String status : new String[] {"cancelled", "paused"}) {
            ring(status, false);
            LocalTimerStore.apply(context, record(status, today, status, 2, false));
            assertNull(status, AlarmRings.current(context));
        }
    }

    @Test
    public void anAnswerKeepsWaitingWithoutTheServer() throws Exception {
        ring("a", false);
        AlarmRings.answer(context, AlarmRings.current(context).key, AlarmRings.STOP);
        LocalTimerStore.retryPendingSync(context);
        assertEquals(1, waiting().length());
    }

    @Test
    public void signingOutForgetsRingsAndAnswers() throws Exception {
        ring("a", false);
        AlarmRings.answer(context, AlarmRings.current(context).key, AlarmRings.STOP);
        ring("b", false);
        LocalTimerStore.clear(context);
        assertNull(AlarmRings.current(context));
        assertEquals(0, waiting().length());
        assertTrue(AlarmRings.offer(context, notice("a", today)));
    }

    @Test
    public void aRingLeftFromHoursAgoDoesNotStartAgain() {
        AlarmRings.offer(context, new AlarmRings.Ring("old", today, "old", today, "", "alarm", 9,
                new JSONObject(), now - AlarmRings.STALE_MS - 1));
        AlarmRings.offer(context, notice("a", today));
        assertEquals("a", AlarmRings.current(context).timerId);
        assertEquals(1, AlarmRings.count(context));
    }

    @Test
    public void theNotificationOpensOverTheLockScreenWithStopSnoozeAndOneMinute() throws Exception {
        ring("a", false);
        Notification n = LocalAlarmRingService.notification(context, AlarmRings.current(context),
                LocalAlarmRingService.CHANNEL).build();
        assertNotNull(n.fullScreenIntent);
        assertEquals(Notification.VISIBILITY_PUBLIC, n.visibility);
        // Android drops the full-screen page of a notification silenced through its group.
        assertEquals(Notification.GROUP_ALERT_ALL, n.getGroupAlertBehavior());
        assertEquals("Stop", n.actions[0].title);
        assertEquals("Snooze 7 min", n.actions[1].title);
        assertEquals("+1 min", n.actions[2].title);
    }

    @Test
    public void theLockScreenPageStopsTheRingAndCloses() throws Exception {
        ring("a", false);
        ActivityController<AlarmRingActivity> page = Robolectric.buildActivity(AlarmRingActivity.class).setup();
        View root = page.get().findViewById(android.R.id.content);
        // Turned, covered or closed: not an answer.
        page.recreate();
        assertNotNull(AlarmRings.current(context));
        root = page.get().findViewById(android.R.id.content);
        TextView stop = root.findViewWithTag(AlarmRings.STOP);
        assertEquals("Stop", stop.getText().toString());
        assertEquals("Snooze 7 min", ((TextView) root.findViewWithTag(AlarmRings.SNOOZE)).getText().toString());
        stop.performClick();
        assertNull(AlarmRings.current(context));
        assertTrue(page.get().isFinishing());
        assertEquals("timer_stop", waiting().getJSONObject(0).getString("callback"));
    }

    @Test
    public void theNoticeCarriesTheRingItIsAbout() {
        PushNotice alarm = PushNotice.parse("{\"category\":\"timers\",\"kind\":\"alarm\",\"title\":\"Alarm\","
                + "\"priority\":5,\"data\":{\"timer_id\":\"a\",\"occurrence\":\"" + today + "\"},\"actions\":["
                + "{\"type\":\"callback\",\"label\":\"Snooze\",\"callback\":\"timer_snooze\","
                + "\"params\":{\"title\":\"Wake up\"}}]}");
        assertTrue(alarm.isAlarmRing());
        assertEquals("a", alarm.timerId);
        assertEquals(today, alarm.occurrence);
        assertTrue(alarm.snoozeParams().contains("Wake up"));
        PushNotice ended = PushNotice.parse("{\"category\":\"timers\",\"kind\":\"timer_ring_ended\","
                + "\"title\":\"Timer updated\",\"priority\":5,\"data\":{\"timer_id\":\"a\"}}");
        assertTrue(ended.isRingEnded());
        assertFalse(ended.isAlarmRing());
    }
}
