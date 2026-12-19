package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotEquals;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

/**
 * The Jarvis notice inside a stream message (docs/PUSH.md): which
 * conversation a chat belongs to, which notification a tag replaces, which
 * pages may be opened and which action buttons are usable.
 */
public class PushNoticeTest {

    private static final String CHAT = "{\"id\":\"n1\",\"category\":\"chat\",\"kind\":\"chat\","
        + "\"title\":\"Alex\",\"body\":\"On my way\",\"priority\":4,\"tag\":\"chat:abc123\","
        + "\"data\":{\"url\":\"/family?chat=abc123\"},"
        + "\"actions\":["
        + "{\"label\":\"Reply\",\"type\":\"reply\",\"callback\":\"chat_reply\",\"params\":{\"token\":\"abc123\"}},"
        + "{\"label\":\"Open\",\"type\":\"view\",\"url\":\"/family?chat=abc123\"}]}";

    @Test
    public void readsTheContractExample() {
        PushNotice n = PushNotice.parse(CHAT);
        assertEquals("chat", n.category);
        assertEquals("Alex", n.title);
        assertEquals("On my way", n.body);
        assertEquals(4, n.priority);
        assertEquals("/family?chat=abc123", n.path);
        assertEquals(2, n.actions.size());
        assertTrue(n.actions.get(0).isReply());
        assertEquals("chat_reply", n.actions.get(0).callback);
        assertEquals("{\"token\":\"abc123\"}", n.actions.get(0).params);
        assertTrue(n.actions.get(1).isView());
    }

    @Test
    public void aChatBelongsToTheConversationInItsTag() {
        assertEquals("abc123", PushNotice.parse(CHAT).chatToken());
    }

    @Test
    public void dataTokenWinsOverTheTag() {
        PushNotice n = PushNotice.parse("{\"kind\":\"chat\",\"title\":\"M\",\"body\":\"hi\","
            + "\"tag\":\"chat:old\",\"data\":{\"token\":\"t9\"}}");
        assertEquals("t9", n.chatToken());
    }

    @Test
    public void aFindPhoneNoticeIsRecognisedByKindOrTag() {
        assertTrue(PushNotice.parse("{\"kind\":\"find_phone\",\"title\":\"Find my phone\",\"body\":\"Ringing\"}")
                .isFindPhone());
        assertTrue(PushNotice.parse("{\"tag\":\"find_phone\",\"title\":\"Find my phone\",\"body\":\"Ringing\"}")
                .isFindPhone());
        assertFalse(PushNotice.parse("{\"kind\":\"chat\",\"title\":\"M\",\"body\":\"hi\"}").isFindPhone());
    }

    @Test
    public void aNonChatNoticeIsNotGroupedAsAConversation() {
        PushNotice n = PushNotice.parse("{\"category\":\"timers\",\"title\":\"Timer\",\"body\":\"Done\","
            + "\"tag\":\"chat:looks-like-one\"}");
        assertNull(n.chatToken());
        assertFalse(n.isChat());
    }

    @Test
    public void theSameTagReplacesTheSameNotification() {
        PushNotice first = PushNotice.parse("{\"id\":\"1\",\"category\":\"timers\",\"title\":\"Pasta\","
            + "\"body\":\"5 min left\",\"tag\":\"timer:pasta\"}");
        PushNotice second = PushNotice.parse("{\"id\":\"2\",\"category\":\"timers\",\"title\":\"Pasta\","
            + "\"body\":\"Done\",\"tag\":\"timer:pasta\"}");
        assertEquals(first.notificationId(), second.notificationId());
    }

    @Test
    public void untaggedNoticesEachGetTheirOwnNotification() {
        PushNotice a = PushNotice.parse("{\"id\":\"1\",\"title\":\"A\",\"body\":\"same\"}");
        PushNotice b = PushNotice.parse("{\"id\":\"2\",\"title\":\"A\",\"body\":\"same\"}");
        assertNotEquals(a.notificationId(), b.notificationId());
    }

    @Test
    public void missingCategoryIsGeneralAndPriorityIsClamped() {
        PushNotice n = PushNotice.parse("{\"title\":\"x\",\"body\":\"y\",\"priority\":9}");
        assertEquals(PushCategories.GENERAL, n.category);
        assertEquals(5, n.priority);
        assertEquals(1, PushNotice.parse("{\"title\":\"x\",\"priority\":0}").priority);
        assertEquals(3, PushNotice.parse("{\"title\":\"x\"}").priority);
    }

    @Test
    public void onlyPagesInsideTheAppCanBeOpened() {
        assertEquals("/family", PushNotice.safePath("/family"));
        assertEquals("", PushNotice.safePath("https://evil.example/"));
        assertEquals("", PushNotice.safePath("//evil.example/"));
        assertEquals("", PushNotice.safePath("/\\evil.example"));
        assertEquals("", PushNotice.safePath("javascript:alert(1)"));
        assertEquals("", PushNotice.safePath(null));
    }

    @Test
    public void viewButtonsOpenAppPagesOrHttpsWebPages() {
        String directions = "https://www.openstreetmap.org/?mlat=39.45671&mlon=-104.48466#map=17/39.45671/-104.48466";
        assertEquals("/wander?person=ana", PushNotice.safeActionUrl("/wander?person=ana"));
        assertEquals(directions, PushNotice.safeActionUrl(directions));
        assertEquals("", PushNotice.safeActionUrl("http://www.openstreetmap.org/"));
        assertEquals("", PushNotice.safeActionUrl("https://"));
        assertEquals("", PushNotice.safeActionUrl("https://user@evil.example/"));
        assertEquals("", PushNotice.safeActionUrl("https://evil example/"));
        assertEquals("", PushNotice.safeActionUrl("javascript:alert(1)"));
        assertEquals("", PushNotice.safeActionUrl("intent://scan#Intent;end"));
        assertEquals("", PushNotice.safeActionUrl("//evil.example/"));
        assertEquals("", PushNotice.safeActionUrl(null));
        StringBuilder longUrl = new StringBuilder("https://example.org/");
        while (longUrl.length() <= PushNotice.MAX_URL_LENGTH) longUrl.append('a');
        assertEquals("", PushNotice.safeActionUrl(longUrl.toString()));
    }

    @Test
    public void anSosKeepsItsDirectionsButtonForTheBrowser() {
        PushNotice n = PushNotice.parse("{\"category\":\"family_safety\",\"title\":\"SOS\",\"body\":\"Ana needs help\","
            + "\"data\":{\"url\":\"/wander?person=ana\"},\"actions\":["
            + "{\"label\":\"Map\",\"type\":\"view\",\"url\":\"/wander?person=ana\"},"
            + "{\"label\":\"Directions\",\"type\":\"view\",\"url\":\"https://www.openstreetmap.org/?mlat=1&mlon=2\"}]}");
        assertEquals(2, n.actions.size());
        assertFalse(n.actions.get(0).isExternal());
        assertTrue(n.actions.get(1).isExternal());
        assertEquals("https://www.openstreetmap.org/?mlat=1&mlon=2", n.actions.get(1).url);
    }

    @Test
    public void theNoticeTapStillOpensOnlyAnAppPage() {
        PushNotice n = PushNotice.parse("{\"title\":\"x\",\"data\":{\"url\":\"https://example.org/\"}}");
        assertEquals("", n.path);
    }

    @Test
    public void unusableActionsAreDroppedAndAtMostThreeKept() {
        PushNotice n = PushNotice.parse("{\"title\":\"Raven\",\"body\":\"Approve?\",\"actions\":["
            + "{\"label\":\"Open\",\"type\":\"view\",\"url\":\"http://elsewhere\"},"
            + "{\"label\":\"\",\"type\":\"callback\",\"callback\":\"raven_approve\"},"
            + "{\"label\":\"Mystery\",\"type\":\"http\",\"url\":\"/x\"},"
            + "{\"label\":\"Approve\",\"type\":\"callback\",\"callback\":\"raven_approve\"},"
            + "{\"label\":\"Reject\",\"type\":\"callback\",\"callback\":\"raven_reject\"},"
            + "{\"label\":\"Open\",\"type\":\"view\",\"url\":\"/admin\"},"
            + "{\"label\":\"Fourth\",\"type\":\"view\",\"url\":\"/\"}]}");
        assertEquals(3, n.actions.size());
        assertEquals("Approve", n.actions.get(0).label);
        assertEquals("{}", n.actions.get(0).params);
        assertEquals("Reject", n.actions.get(1).label);
        assertEquals("/admin", n.actions.get(2).url);
    }

    @Test
    public void textThatIsNotANoticeIsRejected() {
        assertNull(PushNotice.parse("Backup failed on nas"));
        assertNull(PushNotice.parse("{}"));
        assertNull(PushNotice.parse(null));
    }

    @Test
    public void plainTextIsShownAsAnOtherNotice() {
        PushNotice n = PushNotice.plain("m1", "", "Backup failed on nas");
        assertEquals("Jarvis", n.title);
        assertEquals("Backup failed on nas", n.body);
        assertEquals(PushCategories.GENERAL, n.category);
        assertTrue(n.actions.isEmpty());
    }

    @Test
    public void aScreenTimeNoticeIsRecognisedByItsCategoryAndTag() {
        PushNotice lock = PushNotice.parse("{\"id\":\"s1\",\"category\":\"family_safety\","
                + "\"kind\":\"family_safety\",\"title\":\"Phone paused\",\"body\":\"A parent paused your phone.\","
                + "\"tag\":\"screen-time:kid\"}");
        assertTrue(lock.isScreenTime());
        // A family-safety notice that is not screen time is left alone.
        assertFalse(PushNotice.parse("{\"category\":\"family_safety\",\"title\":\"SOS\",\"body\":\"help\","
                + "\"tag\":\"sos:kid\"}").isScreenTime());
        // A screen-time tag under another category is not one either.
        assertFalse(PushNotice.parse("{\"category\":\"general\",\"title\":\"x\",\"body\":\"y\","
                + "\"tag\":\"screen-time:kid\"}").isScreenTime());
        assertFalse(PushNotice.parse(CHAT).isScreenTime());
    }

    @Test
    public void aParentsRuleChangeIsADataOnlyRefreshSignal() {
        PushNotice signal = PushNotice.parse("{\"id\":\"r1\",\"category\":\"family_safety\","
                + "\"kind\":\"screen_time_refresh\",\"title\":\"Screen time updated\","
                + "\"body\":\"A parent changed your screen time settings.\",\"priority\":2,"
                + "\"tag\":\"screen-time:rules:kid\",\"signal\":true}");
        assertTrue(signal.isScreenTimeRefresh());
        // Still a screen-time notice, so an older app that shows it also re-reads.
        assertTrue(signal.isScreenTime());
        assertFalse(signal.isPauseNotice());
        // An ordinary screen-time notice is shown, not swallowed.
        assertFalse(PushNotice.parse("{\"category\":\"family_safety\",\"kind\":\"family_safety\","
                + "\"title\":\"Bonus time\",\"body\":\"A parent added 15 minutes for today.\","
                + "\"tag\":\"screen-time:kid\"}").isScreenTimeRefresh());
    }

    @Test
    public void anApprovedChoreIsAScreenTimeNoticeSoTheLockReReadsAtOnce() {
        PushNotice chores = PushNotice.parse("{\"category\":\"family_safety\",\"kind\":\"family_safety\","
                + "\"title\":\"3 chores approved today\",\"body\":\"Nice work!\","
                + "\"tag\":\"screen-time:chores-approved:kid\"}");
        assertTrue(chores.isScreenTime());
        assertFalse(chores.isPauseNotice());
    }

    @Test
    public void alarmAndPhoneTimerNoticesRingOnTheAlarmStream() {
        PushNotice alarm = PushNotice.parse("{\"id\":\"a1\",\"category\":\"timers\",\"kind\":\"alarm\","
                + "\"title\":\"🌅 Alarm: Wake up\",\"body\":\"Wake up (Morning Melody)\",\"priority\":5,"
                + "\"tag\":\"timer:a1\",\"data\":{\"url\":\"/communication\",\"ring_phone\":true,"
                + "\"sound\":\"morning_melody\",\"emoji\":\"🌅\"}}");
        assertTrue(alarm.isAlarmRing());
        assertTrue(alarm.ringPhone);
        assertEquals("morning_melody", alarm.sound);
        assertEquals("🌅", alarm.emoji);

        PushNotice quietTimer = PushNotice.parse("{\"id\":\"t1\",\"category\":\"timers\",\"kind\":\"timer\","
                + "\"title\":\"Timer: Pasta\",\"body\":\"Pasta is done\",\"priority\":4,"
                + "\"data\":{\"ring_phone\":false}}");
        assertFalse(quietTimer.isAlarmRing());

        PushNotice phoneTimer = PushNotice.parse("{\"id\":\"t2\",\"category\":\"timers\",\"kind\":\"timer\","
                + "\"title\":\"🥚 Timer: Eggs\",\"body\":\"Eggs is done\",\"priority\":4,"
                + "\"data\":{\"ring_phone\":true,\"emoji\":\"🥚\"}}");
        assertTrue(phoneTimer.isAlarmRing());
    }

    @Test
    public void aTimerSyncSignalCarriesTheRecordAndShowsNothing() {
        PushNotice n = PushNotice.parse("{\"id\":\"s1\",\"category\":\"timers\",\"kind\":\"timer_sync\","
                + "\"title\":\"Timer updated\",\"body\":\"'Wake up' is set and saved on your devices.\","
                + "\"priority\":2,\"tag\":\"timer-sync:t1\",\"data\":{\"timer\":{\"timer_id\":\"t1\","
                + "\"type\":\"alarm\",\"expires_at\":\"2026-12-19T12:00:00Z\","
                + "\"status\":\"active\",\"version\":3}}}");
        assertTrue(n.isTimerSync());
        // Data-only: never the alarm stream (that is the server's firing notice).
        assertFalse(n.isAlarmRing());
        assertTrue(n.timerJson.contains("\"timer_id\":\"t1\""));
        assertTrue(n.timerJson.contains("\"version\":3"));
        // The record parses with the same rules the store uses.
        LocalTimerRules.Record r = LocalTimerRules.parse(n.timerJson);
        assertEquals("t1", r.timerId);
        assertEquals(LocalTimerRules.STATUS_ACTIVE, r.status);
    }

    @Test
    public void timerJsonIsEmptyForEverythingElse() {
        assertEquals("", PushNotice.parse(CHAT).timerJson);
        assertFalse(PushNotice.parse(CHAT).isTimerSync());
        // The kind alone identifies the signal, data or not.
        assertTrue(PushNotice.parse("{\"kind\":\"timer_sync\",\"title\":\"x\",\"body\":\"y\",\"data\":{}}")
                .isTimerSync());
        assertEquals("", PushNotice.plain("p1", "T", "B").timerJson);
    }

    @Test
    public void aPreviewKeepsTheTimerRecord() {
        PushNotice n = PushNotice.parse("{\"id\":\"s2\",\"category\":\"timers\",\"kind\":\"timer_sync\","
                + "\"title\":\"Timer updated\",\"body\":\"b\",\"data\":{\"timer\":{\"timer_id\":\"t2\"}}}");
        assertEquals(n.timerJson, n.withPreview("decrypted").timerJson);
        assertTrue(n.withPreview("decrypted").isTimerSync());
    }
}
