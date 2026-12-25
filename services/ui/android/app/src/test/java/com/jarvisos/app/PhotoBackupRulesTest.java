package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;

/** What the photo backup may take and when it waits. */
public class PhotoBackupRulesTest {

    @Test
    public void anAlbumOfBelovedIsNeitherOfferedNorSentEvenWhenItWasChosen() {
        assertEquals(Arrays.asList("Camera", "trips"),
                new ArrayList<>(PhotoBackupRules.allowed(Arrays.asList("trips", "Beloved", "our BELOVED days", "", " Camera "))));
        Set<String> chosen = new HashSet<>(Arrays.asList("Camera", "Beloved"));
        assertTrue(PhotoBackupRules.shouldSend("Camera", false, chosen, false));
        assertFalse(PhotoBackupRules.shouldSend("Beloved", false, chosen, true));
        assertFalse(PhotoBackupRules.shouldSend(null, false, chosen, true));
    }

    @Test
    public void onlyChosenAlbumsAndVideosOnlyWhenWanted() {
        Set<String> chosen = PhotoBackupRules.defaultChosen();
        assertFalse(PhotoBackupRules.shouldSend("Screenshots", false, chosen, true));
        assertFalse(PhotoBackupRules.shouldSend("Camera", true, chosen, false));
        assertTrue(PhotoBackupRules.shouldSend("Camera", true, chosen, true));
    }

    @Test
    public void itSaysWhyItWaits() {
        assertEquals("off", PhotoBackupRules.waiting(false, true, true, false, true, true, true, false, false));
        assertEquals("signed_out", PhotoBackupRules.waiting(true, false, false, false, true, true, true, false, false));
        assertEquals("other_person", PhotoBackupRules.waiting(true, true, false, false, true, true, true, false, false));
        assertEquals("paused", PhotoBackupRules.waiting(true, true, true, true, true, true, true, false, false));
        assertEquals("no_permission", PhotoBackupRules.waiting(true, true, true, false, false, true, true, false, false));
        assertEquals("no_wifi", PhotoBackupRules.waiting(true, true, true, false, true, true, false, false, false));
        assertEquals("not_charging", PhotoBackupRules.waiting(true, true, true, false, true, true, true, true, false));
        assertEquals("", PhotoBackupRules.waiting(true, true, true, false, true, false, false, false, false));
    }

    @Test
    public void onlyA2xxCountsAsSaved() {
        for (int status : new int[]{0, 302, 401, 403, 404, 408, 409, 425, 429, 500, 502, 503, 507}) {
            PhotoBackupRules.Verdict verdict = PhotoBackupRules.verdict(status);
            assertTrue(status + " " + verdict,
                    verdict == PhotoBackupRules.Verdict.FAILED || verdict == PhotoBackupRules.Verdict.END_PASS);
        }
        assertEquals(PhotoBackupRules.Verdict.SAVED, PhotoBackupRules.verdict(201));
        assertEquals(PhotoBackupRules.Verdict.REFUSED, PhotoBackupRules.verdict(413));
    }
}
