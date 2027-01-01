package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;

/** What the photo backup remembers, and that it is each person's own. */
@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34)
public class PhotoBackupLedgerTest {

    private static PhotoBackupPass.Item item(long id) {
        PhotoBackupPass.Item item = new PhotoBackupPass.Item();
        item.id = id;
        return item;
    }

    @Test
    public void itSurvivesAndKeepsPeopleApart() {
        try (PhotoBackupLedger alex = new PhotoBackupLedger(RuntimeEnvironment.getApplication(), "alex", "test.db")) {
            alex.failed(item(1));
            alex.failed(item(1));
            assertEquals(Integer.valueOf(2), alex.tries().get(item(1).key()));
            assertTrue(alex.settled().isEmpty());
            alex.saved(item(1), true);
            alex.refused(item(2), 413);
            assertTrue(alex.tries().isEmpty());
        }
        try (PhotoBackupLedger again = new PhotoBackupLedger(RuntimeEnvironment.getApplication(), "alex", "test.db");
             PhotoBackupLedger sam = new PhotoBackupLedger(RuntimeEnvironment.getApplication(), "sam", "test.db")) {
            assertEquals(2, again.settled().size());
            assertEquals(1, again.savedCount());
            assertEquals(1, again.refusedCount());
            assertFalse(sam.settled().contains(item(1).key()));
        }
    }

    @Test
    public void onASharedTabletItIsTheirsWhoSwitchedItOn() {
        android.content.Context app = RuntimeEnvironment.getApplication();
        android.content.SharedPreferences signIn = TokenBridgePlugin.prefs(app);
        assertFalse(PhotoBackup.switchOn(app, true));
        signIn.edit().putString(TokenBridgePlugin.KEY_USERNAME, "Alex").putString(TokenBridgePlugin.KEY_API_KEY, "k").commit();
        assertTrue(PhotoBackup.switchOn(app, true));
        PhotoBackup.choose(app, false, null, null, null, java.util.Arrays.asList("Trips", "Beloved"));
        assertEquals(java.util.Collections.singleton("Trips"), PhotoBackup.albums(app));
        signIn.edit().putString(TokenBridgePlugin.KEY_USERNAME, "sam").commit();
        assertEquals(PhotoBackupRules.WAIT_OTHER_PERSON, PhotoBackup.waiting(app));
        assertTrue(PhotoBackup.switchOn(app, true));
        assertEquals("another person's albums are not theirs", PhotoBackupRules.defaultChosen(), PhotoBackup.albums(app));
        assertTrue(PhotoBackup.wifiOnly(app));
    }

    @Test
    public void userPreferencesAreResetWhenAnotherUserSwitchesOn() {
        android.content.Context app = RuntimeEnvironment.getApplication();
        android.content.SharedPreferences signIn = TokenBridgePlugin.prefs(app);
        // Alex switches on and chooses their preferences
        signIn.edit().putString(TokenBridgePlugin.KEY_USERNAME, "Alex").putString(TokenBridgePlugin.KEY_API_KEY, "k").commit();
        PhotoBackup.switchOn(app, true);
        PhotoBackup.choose(app, false, false, true, false, java.util.Arrays.asList("Camera", "Vacation"));
        assertFalse(PhotoBackup.wifiOnly(app));
        assertFalse(PhotoBackup.chargingOnly(app));
        assertTrue(PhotoBackup.videosToo(app));
        assertEquals(java.util.Arrays.asList("Camera", "Vacation"), new java.util.ArrayList<>(PhotoBackup.albums(app)));
        // Alex switches off
        PhotoBackup.switchOff(app);
        // Sam signs in (simulating using their own phone or a shared tablet)
        signIn.edit().putString(TokenBridgePlugin.KEY_USERNAME, "Sam").putString(TokenBridgePlugin.KEY_API_KEY, "k").commit();
        PhotoBackup.switchOn(app, true);
        // Sam should get default preferences, not Alex's choices
        assertTrue(PhotoBackup.wifiOnly(app));
        assertFalse(PhotoBackup.chargingOnly(app));
        assertFalse(PhotoBackup.videosToo(app));
        assertEquals(PhotoBackupRules.defaultChosen(), PhotoBackup.albums(app));
    }
}
