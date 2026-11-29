package com.jarvisos.app;

import java.util.Collection;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.Set;

/**
 * What the screen-time lock does to media, decided without Android so it can be
 * tested on the JVM. The guard asks for the active media sessions and passes
 * their packages and playback state here; this says which apps to pause/stop,
 * which to close, and whether the lock may take audio focus.
 *
 * <p>Exempt apps (the always-allowed list, calls and telecom, the launcher, and
 * Jarvis itself) are never touched, so a locked child can still call a parent
 * and Jarvis can still speak. While a phone or video call is in progress the
 * lock does nothing at all: taking audio focus then would cut the call, and
 * closing an app could close the call itself.
 */
public final class LockMediaRules {

    private LockMediaRules() {}

    /** One app's active media session, as far as the guard needs it. */
    public static final class Session {
        public final String pkg;
        public final boolean playing;

        public Session(String pkg, boolean playing) {
            this.pkg = pkg;
            this.playing = playing;
        }
    }

    /**
     * The packages to pause/stop, the packages to close, and whether to hold
     * audio focus. {@code close} always contains the playing packages; the guard
     * adds the app windows in front before it closes anything.
     */
    public static final class Plan {
        public final Set<String> stop;
        public final Set<String> close;
        public final boolean holdFocus;

        Plan(Set<String> stop, Set<String> close, boolean holdFocus) {
            this.stop = Collections.unmodifiableSet(new LinkedHashSet<>(stop));
            this.close = Collections.unmodifiableSet(new LinkedHashSet<>(close));
            this.holdFocus = holdFocus;
        }
    }

    /**
     * A screen-time lock just landed (or its cover went up). Every non-exempt
     * session is paused and stopped; the ones that were playing are closed.
     * While a call is in progress nothing is touched and no focus is taken.
     */
    public static Plan forLock(Collection<Session> sessions, Collection<String> exempt, boolean inCall) {
        if (inCall) return new Plan(Collections.emptySet(), Collections.emptySet(), false);
        Set<String> stop = new LinkedHashSet<>();
        Set<String> close = new LinkedHashSet<>();
        if (sessions != null) {
            for (Session session : sessions) {
                if (session == null || blank(session.pkg) || isExempt(session.pkg, exempt)) continue;
                stop.add(session.pkg);
                if (session.playing) close.add(session.pkg);
            }
        }
        // The lock holds focus for as long as it is in force, even when no
        // session is active yet, so an app that starts behind the lock still
        // loses audio. A call is the one exception.
        return new Plan(stop, close, true);
    }

    /**
     * One app is blocked (its own minutes ran out, or a parent switched it
     * off): only that app's sessions are stopped and only it is closed; other
     * apps keep playing. A blocked exempt app (a call app, the launcher) is
     * left alone, and nothing is touched during a call.
     */
    public static Plan forBlock(Collection<Session> sessions, String blockedPkg,
                                Collection<String> exempt, boolean inCall) {
        if (inCall || blank(blockedPkg) || isExempt(blockedPkg, exempt)) {
            return new Plan(Collections.emptySet(), Collections.emptySet(), false);
        }
        Set<String> stop = new LinkedHashSet<>();
        if (sessions != null) {
            for (Session session : sessions) {
                if (session != null && blockedPkg.equals(session.pkg)) stop.add(session.pkg);
            }
        }
        // Close the app even when it has no live session: it may be showing a
        // video in picture-in-picture or about to start its audio again.
        return new Plan(stop, Collections.singleton(blockedPkg), false);
    }

    /**
     * Whether the lock may hold audio focus right now: only while a lock is
     * actually in force, never over a call, and never over an exempt app that
     * is already playing (Jarvis speaking from the lock, an always-allowed
     * player). Whenever this is false the guard abandons the focus it held, so
     * the lock can never keep it after it ends or the guard stops.
     */
    public static boolean shouldHoldFocus(boolean lockInForce, boolean inCall, boolean exemptMediaPlaying) {
        return lockInForce && !inCall && !exemptMediaPlaying;
    }

    /** Whether this package belongs to someone the lock must never touch. */
    public static boolean isExempt(String pkg, Collection<String> exempt) {
        return pkg != null && exempt != null && exempt.contains(pkg);
    }

    private static boolean blank(String value) {
        return value == null || value.isEmpty();
    }
}
