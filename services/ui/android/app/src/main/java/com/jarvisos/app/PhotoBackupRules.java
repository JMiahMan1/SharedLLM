package com.jarvisos.app;

import java.util.Collection;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.Locale;
import java.util.Set;
import java.util.TreeSet;

/**
 * What a phone's photo backup may take, when it waits, and what a server's answer means.
 * Plain Java, tested on the JVM; {@link PhotoBackupPass} applies it.
 *
 * Two rules hold whatever anybody chose: the backup only reads from the phone, and an album
 * whose name contains "Beloved" is neither offered nor sent.
 */
final class PhotoBackupRules {
    /** Where the phone's own camera saves. The only album chosen on a fresh start. */
    static final String CAMERA_ALBUM = "Camera";
    private static final String PRIVATE_ALBUM_MARK = "beloved";

    static final String WAIT_NONE = "";
    static final String WAIT_OFF = "off";
    static final String WAIT_PAUSED = "paused";
    static final String WAIT_NO_WIFI = "no_wifi";
    static final String WAIT_NOT_CHARGING = "not_charging";
    static final String WAIT_NO_PERMISSION = "no_permission";
    static final String WAIT_SIGNED_OUT = "signed_out";
    /** Somebody else is signed in on this phone than the person who switched the backup on. */
    static final String WAIT_OTHER_PERSON = "other_person";

    static final String PROBLEM_NO_ACCOUNT = "no_account";
    static final String PROBLEM_NOT_ALLOWED = "not_allowed";
    static final String PROBLEM_SERVER = "server";

    enum Verdict { SAVED, REFUSED, END_PASS, FAILED }

    private PhotoBackupRules() {}

    static boolean albumAllowed(String album) {
        return album != null && !album.trim().isEmpty()
                && !album.toLowerCase(Locale.ROOT).contains(PRIVATE_ALBUM_MARK);
    }

    /** The albums that may be offered or kept as chosen, by name. */
    static Set<String> allowed(Collection<String> albums) {
        Set<String> out = new TreeSet<>(String.CASE_INSENSITIVE_ORDER);
        for (String album : albums) if (albumAllowed(album)) out.add(album.trim());
        return out;
    }

    static Set<String> defaultChosen() {
        return new LinkedHashSet<>(Collections.singletonList(CAMERA_ALBUM));
    }

    static boolean shouldSend(String album, boolean video, Set<String> chosen, boolean videosToo) {
        return albumAllowed(album) && (videosToo || !video) && chosen.contains(album.trim());
    }

    /** Why nothing goes right now, the reason the person can do most about first. */
    static String waiting(boolean enabled, boolean signedIn, boolean ownersPhone, boolean paused, boolean permission,
                          boolean wifiOnly, boolean onWifi, boolean chargingOnly, boolean charging) {
        if (!enabled) return WAIT_OFF;
        if (!signedIn) return WAIT_SIGNED_OUT;
        if (!ownersPhone) return WAIT_OTHER_PERSON;
        if (paused) return WAIT_PAUSED;
        if (!permission) return WAIT_NO_PERMISSION;
        if (wifiOnly && !onWifi) return WAIT_NO_WIFI;
        if (chargingOnly && !charging) return WAIT_NOT_CHARGING;
        return WAIT_NONE;
    }

    /**
     * What an answer to one file means. Only a 2xx is "saved". A file is given up only when the server
     * says that this very file will never do; everything else keeps it for later, or it would be missing
     * from the backup without anybody knowing.
     */
    static Verdict verdict(int status) {
        if (status >= 200 && status < 300) return Verdict.SAVED;
        switch (status) {
            case 400: case 413: case 415: case 422: return Verdict.REFUSED;
            case 401: case 403: case 404: case 405: case 409: return Verdict.END_PASS;
            default: return Verdict.FAILED;
        }
    }

    static String problem(int status) {
        if (status == 409) return PROBLEM_NO_ACCOUNT;
        if (status == 401 || status == 403) return PROBLEM_NOT_ALLOWED;
        return PROBLEM_SERVER;
    }

}
