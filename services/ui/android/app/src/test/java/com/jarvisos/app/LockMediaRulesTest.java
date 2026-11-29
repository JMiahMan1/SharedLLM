package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

import org.junit.Test;

public class LockMediaRulesTest {

    private static final String JARVIS = "com.jarvisos.app";
    private static final String YOUTUBE = "com.google.android.youtube";
    private static final String SPOTIFY = "com.spotify.music";
    private static final String DIALER = "com.google.android.dialer";
    private static final String LAUNCHER = "com.android.launcher3";
    private static final String WHATSAPP = "com.whatsapp";

    private static Set<String> set(String... items) {
        return new LinkedHashSet<>(Arrays.asList(items));
    }

    /** Calls, telecom, the launcher, Jarvis, and whatever the parents always allow. */
    private static final Set<String> EXEMPT = set(
            JARVIS, DIALER, LAUNCHER, "com.android.phone", "com.android.incallui",
            "com.android.server.telecom", "com.android.systemui", "com.example.always");

    private static List<LockMediaRules.Session> sessions(LockMediaRules.Session... items) {
        return Arrays.asList(items);
    }

    private static LockMediaRules.Session playing(String pkg) {
        return new LockMediaRules.Session(pkg, true);
    }

    private static LockMediaRules.Session paused(String pkg) {
        return new LockMediaRules.Session(pkg, false);
    }

    @Test
    public void exemptPackagesAreNeverStopped() {
        LockMediaRules.Plan plan = LockMediaRules.forLock(sessions(
                playing(YOUTUBE), playing(SPOTIFY), playing(JARVIS),
                playing(DIALER), playing(LAUNCHER), playing("com.example.always")), EXEMPT, false);

        assertEquals(set(YOUTUBE, SPOTIFY), plan.stop);
        assertEquals(set(YOUTUBE, SPOTIFY), plan.close);
        assertTrue(plan.holdFocus);
    }

    @Test
    public void jarvisOwnSessionIsUntouched() {
        LockMediaRules.Plan plan = LockMediaRules.forLock(sessions(playing(JARVIS)), EXEMPT, false);

        assertTrue(plan.stop.isEmpty());
        assertTrue(plan.close.isEmpty());
        assertTrue(plan.holdFocus);
    }

    @Test
    public void aCallTakesNoFocusAndLeavesCallAppsAlone() {
        LockMediaRules.Plan plan = LockMediaRules.forLock(sessions(
                playing(DIALER), playing(WHATSAPP), playing(YOUTUBE)), EXEMPT, true);

        assertTrue(plan.stop.isEmpty());
        assertTrue(plan.close.isEmpty());
        assertFalse(plan.holdFocus);
    }

    @Test
    public void youtubePlayingAtLockIsStoppedAndClosed() {
        LockMediaRules.Plan plan = LockMediaRules.forLock(sessions(playing(YOUTUBE)), EXEMPT, false);

        assertEquals(Collections.singleton(YOUTUBE), plan.stop);
        assertEquals(Collections.singleton(YOUTUBE), plan.close);
        assertTrue(plan.holdFocus);
    }

    @Test
    public void aSessionThatResumesWhileLockedIsStoppedAgain() {
        LockMediaRules.Plan first = LockMediaRules.forLock(sessions(paused(YOUTUBE)), EXEMPT, false);
        assertEquals(Collections.singleton(YOUTUBE), first.stop);
        assertTrue(first.close.isEmpty());

        LockMediaRules.Plan resumed = LockMediaRules.forLock(sessions(playing(YOUTUBE)), EXEMPT, false);
        assertEquals(Collections.singleton(YOUTUBE), resumed.stop);
        assertEquals(Collections.singleton(YOUTUBE), resumed.close);
    }

    @Test
    public void lockFocusIsNeverHeldOnceTheLockEndsOrACallOrExemptAudioOwnsIt() {
        assertTrue(LockMediaRules.shouldHoldFocus(true, false, false));
        // The guard abandons focus in each of these cases, so it cannot leak.
        assertFalse(LockMediaRules.shouldHoldFocus(true, true, false));
        assertFalse(LockMediaRules.shouldHoldFocus(true, false, true));
        assertFalse(LockMediaRules.shouldHoldFocus(false, false, false));
    }

    @Test
    public void appBlockStopsOnlyTheBlockedPackage() {
        LockMediaRules.Plan plan = LockMediaRules.forBlock(sessions(
                playing(YOUTUBE), playing(SPOTIFY)), YOUTUBE, EXEMPT, false);

        assertEquals(Collections.singleton(YOUTUBE), plan.stop);
        assertEquals(Collections.singleton(YOUTUBE), plan.close);
        assertFalse(plan.holdFocus);
    }

    @Test
    public void appBlockClosesTheAppEvenWithoutALiveSession() {
        LockMediaRules.Plan plan = LockMediaRules.forBlock(
                Collections.<LockMediaRules.Session>emptyList(), YOUTUBE, EXEMPT, false);

        assertTrue(plan.stop.isEmpty());
        assertEquals(Collections.singleton(YOUTUBE), plan.close);
    }

    @Test
    public void appBlockNeverTouchesAnExemptOrCallPackage() {
        LockMediaRules.Plan dialer = LockMediaRules.forBlock(
                sessions(playing(DIALER)), DIALER, EXEMPT, false);
        assertTrue(dialer.stop.isEmpty());
        assertTrue(dialer.close.isEmpty());

        LockMediaRules.Plan duringCall = LockMediaRules.forBlock(
                sessions(playing(YOUTUBE)), YOUTUBE, EXEMPT, true);
        assertTrue(duringCall.stop.isEmpty());
        assertTrue(duringCall.close.isEmpty());
    }
}
