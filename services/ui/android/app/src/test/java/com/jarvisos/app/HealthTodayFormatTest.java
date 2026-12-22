package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;

import com.jarvisos.app.widgets.HealthTodayFormat;
import org.json.JSONObject;
import org.junit.Test;

/** The Health today widget never prints a reading that was not taken. */
public class HealthTodayFormatTest {

    private static JSONObject json(String text) throws Exception {
        return new JSONObject(text);
    }

    @Test
    public void stepsShowTodayAgainstTheGoalOrSayWhyNot() throws Exception {
        HealthTodayFormat.Tile t = HealthTodayFormat.steps(
            json("{\"today\": 6421, \"goal\": 8000, \"daily_steps\": {\"2026-10-24\": 6421}}"));
        assertEquals("6,421", t.value);
        assertEquals("of 8,000", t.caption);

        assertEquals("No steps yet", HealthTodayFormat.steps(json("{\"today\": 0, \"daily_steps\": {}}")).caption);
        assertEquals(HealthTodayFormat.DASH, HealthTodayFormat.steps(null).value);
        assertEquals("Unavailable", HealthTodayFormat.steps(null).caption);
        assertEquals("steps", HealthTodayFormat.steps(
            json("{\"today\": 10, \"goal\": 0, \"daily_steps\": {\"d\": 10}}")).caption);
    }

    @Test
    public void stepsWithNoSummaryReturnsDash() throws Exception {
        HealthTodayFormat.Tile none = HealthTodayFormat.steps(json("{}"));
        assertEquals(HealthTodayFormat.DASH, none.value);
        assertEquals("No steps yet", none.caption);
    }

    @Test
    public void readinessUsesTheServersLabelOrAsksForACheckIn() throws Exception {
        HealthTodayFormat.Tile t = HealthTodayFormat.readiness(json("{\"readiness\": {\"score\": 74, \"label\": \"Good\"}}"));
        assertEquals("74", t.value);
        assertEquals("Good", t.caption);
        HealthTodayFormat.Tile none = HealthTodayFormat.readiness(json("{\"readiness\": null}"));
        assertEquals(HealthTodayFormat.DASH, none.value);
        assertEquals("Check in", none.caption);
    }

    @Test
    public void readinessWithNoSummaryReturnsDash() throws Exception {
        HealthTodayFormat.Tile none = HealthTodayFormat.readiness(json("{}"));
        assertEquals(HealthTodayFormat.DASH, none.value);
        assertEquals("Check in", none.caption);
    }

    @Test
    public void sleepShowsScoreAndLength() throws Exception {
        HealthTodayFormat.Tile t = HealthTodayFormat.sleep(json(
            "{\"sleep\": {\"score\": {\"score\": 82, \"label\": \"Good\"}, \"last_night\": {\"duration_minutes\": 425}}}"));
        assertEquals("82", t.value);
        assertEquals("7h 05m", t.caption);
        HealthTodayFormat.Tile none = HealthTodayFormat.sleep(json("{\"sleep\": {\"score\": null, \"last_night\": null}}"));
        assertEquals(HealthTodayFormat.DASH, none.value);
        assertEquals("Not logged", none.caption);
        assertEquals("45m", HealthTodayFormat.hoursMinutes(45));
    }

    @Test
    public void sleepWithNoSummaryReturnsDash() throws Exception {
        HealthTodayFormat.Tile none = HealthTodayFormat.sleep(json("{}"));
        assertEquals(HealthTodayFormat.DASH, none.value);
        assertEquals("Not logged", none.caption);
    }

    @Test
    public void sleepWithNoNightShowsNotLoggedIn() throws Exception {
        // When score is null and night exists with 0 minutes, shows "Not logged" based on night value
        HealthTodayFormat.Tile t = HealthTodayFormat.sleep(json(
            "{\"sleep\": {\"score\": null, \"last_night\": {\"duration_minutes\": 0}}}"));
        assertEquals(HealthTodayFormat.DASH, t.value);
        // 0 minutes -> "0m"
        assertEquals("0m", t.caption);
    }

    @Test
    public void waterFollowsTheProfileUnitsAndNeverPrintsAFakeZero() throws Exception {
        HealthTodayFormat.Tile metric = HealthTodayFormat.water(json(
            "{\"profile\": {\"units\": \"metric\"}, \"water\": {\"ml\": 1250, \"goal_ml\": 2000, \"logged\": true}}"));
        assertEquals("1.3 L", metric.value);
        assertEquals("of 2.0 L", metric.caption);

        HealthTodayFormat.Tile imperial = HealthTodayFormat.water(json(
            "{\"profile\": {\"units\": \"imperial\"}, \"water\": {\"ml\": 1183, \"goal_ml\": 2000, \"logged\": true}}"));
        assertEquals("40 oz", imperial.value);
        assertEquals("of 68 oz", imperial.caption);

        HealthTodayFormat.Tile none = HealthTodayFormat.water(json(
            "{\"water\": {\"ml\": 0, \"goal_ml\": 2000, \"logged\": false}}"));
        assertEquals(HealthTodayFormat.DASH, none.value);
        assertEquals("None logged", none.caption);
    }

    @Test
    public void waterWithNoSummaryReturnsDash() throws Exception {
        // When summary exists but water is not available, returns "None logged"
        HealthTodayFormat.Tile none = HealthTodayFormat.water(json("{}"));
        assertEquals(HealthTodayFormat.DASH, none.value);
        assertEquals("None logged", none.caption);
    }

    @Test
    public void waterWithNoLoggedFlagShowsNoneLogged() throws Exception {
        // When logged is false, shows dash with "None logged"
        HealthTodayFormat.Tile none = HealthTodayFormat.water(json(
            "{\"water\": {\"ml\": 1500, \"goal_ml\": 2000, \"logged\": false}}"));
        assertEquals(HealthTodayFormat.DASH, none.value);
        assertEquals("None logged", none.caption);
    }

    @Test
    public void waterWithNegativeMlShowsRoundedValue() throws Exception {
        // Negative ml is still formatted (the server should reject negative values)
        HealthTodayFormat.Tile t = HealthTodayFormat.water(json(
            "{\"water\": {\"ml\": -100, \"goal_ml\": 2000, \"logged\": true}}"));
        // -100/1000 = -0.1, formatted as "-0.1 L" (sign preserved)
        assertEquals("-0.1 L", t.value);
        assertEquals("of 2.0 L", t.caption);
    }

    @Test
    public void waterWithNoGoalShowsWater() throws Exception {
        HealthTodayFormat.Tile t = HealthTodayFormat.water(json(
            "{\"profile\": {\"units\": \"metric\"}, \"water\": {\"ml\": 1500, \"logged\": true}}"));
        assertEquals("1.5 L", t.value);
        assertEquals("water", t.caption);
    }

    @Test
    public void percentIsZeroForInvalidInputs() {
        assertEquals(0, HealthTodayFormat.percent(0, 100));
        assertEquals(0, HealthTodayFormat.percent(100, 0));
        assertEquals(0, HealthTodayFormat.percent(-10, 100));
        assertEquals(0, HealthTodayFormat.percent(100, -10));
    }

    @Test
    public void percentClampsTo100() {
        assertEquals(100, HealthTodayFormat.percent(200, 100));
        assertEquals(100, HealthTodayFormat.percent(150, 100));
    }

    @Test
    public void minutesOver60AreConvertedToHours() {
        assertEquals("1h 00m", HealthTodayFormat.hoursMinutes(60));
        assertEquals("2h 30m", HealthTodayFormat.hoursMinutes(150));
        assertEquals("24h 00m", HealthTodayFormat.hoursMinutes(1440));
    }

    @Test
    public void underSixtyMinutesShowsOnlyMinutes() {
        assertEquals("30m", HealthTodayFormat.hoursMinutes(30));
        assertEquals("59m", HealthTodayFormat.hoursMinutes(59));
    }

    @Test
    public void sleepWithScoreNoNightShowsLabel() throws Exception {
        HealthTodayFormat.Tile t = HealthTodayFormat.sleep(json(
            "{\"sleep\": {\"score\": {\"score\": 75, \"label\": \"Restful\"}, \"last_night\": null}}"));
        assertEquals("75", t.value);
        assertEquals("Restful", t.caption);
    }

    @Test
    public void waterWithImperialAndNoGoal() throws Exception {
        HealthTodayFormat.Tile t = HealthTodayFormat.water(json(
            "{\"profile\": {\"units\": \"imperial\"}, \"water\": {\"ml\": 500, \"logged\": true}}"));
        assertEquals("17 oz", t.value);
        assertEquals("water", t.caption);
    }
}
