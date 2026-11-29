package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class WakeMicRulesTest {

    @Test
    public void listeningPrefersThePhoneMic() {
        assertTrue(WakeMicRules.shouldPinBuiltinMic(true));
        assertFalse(WakeMicRules.shouldPinBuiltinMic(false));
    }

    @Test
    public void aBluetoothInputIsRecognised() {
        assertTrue(WakeMicRules.isBluetoothInput(WakeMicRules.TYPE_BLUETOOTH_SCO));
        assertTrue(WakeMicRules.isBluetoothInput(WakeMicRules.TYPE_BLE_HEADSET));
        assertTrue(WakeMicRules.isBluetoothInput(WakeMicRules.TYPE_BLE_SPEAKER));
        assertFalse(WakeMicRules.isBluetoothInput(WakeMicRules.TYPE_BUILTIN_MIC));
    }

    @Test
    public void bluetoothCaptureIsRestartedOnlyWhileMediaMatters() {
        int bt = WakeMicRules.TYPE_BLUETOOTH_SCO;
        int builtin = WakeMicRules.TYPE_BUILTIN_MIC;
        assertTrue(WakeMicRules.shouldRestartOnBuiltin(bt, true, true));
        // No phone mic to move to, or no media to protect: leave the route alone.
        assertFalse(WakeMicRules.shouldRestartOnBuiltin(bt, false, true));
        assertFalse(WakeMicRules.shouldRestartOnBuiltin(bt, true, false));
        // Already on the phone mic: nothing to repair.
        assertFalse(WakeMicRules.shouldRestartOnBuiltin(builtin, true, true));
    }

    @Test
    public void mediaCountsAsRecentForTwoMinutesAfterAPause() {
        assertTrue(WakeMicRules.mediaIsRecent(true, 0, 0));
        assertFalse(WakeMicRules.mediaIsRecent(false, 0, 1000));
        assertTrue(WakeMicRules.mediaIsRecent(false, 10_000, 10_000 + WakeMicRules.RECENT_MEDIA_MS - 1));
        assertFalse(WakeMicRules.mediaIsRecent(false, 10_000, 10_000 + WakeMicRules.RECENT_MEDIA_MS));
        // A clock that went backwards is not evidence of recent playback.
        assertFalse(WakeMicRules.mediaIsRecent(false, 10_000, 9_000));
    }

    @Test
    public void recorderRestartsAreRateLimited() {
        assertTrue(WakeMicRules.mayRestartAgain(0, 10_000));
        assertFalse(WakeMicRules.mayRestartAgain(10_000, 10_000 + WakeMicRules.RESTART_COOLDOWN_MS - 1));
        assertTrue(WakeMicRules.mayRestartAgain(10_000, 10_000 + WakeMicRules.RESTART_COOLDOWN_MS));
    }

    @Test
    public void theCallProfileIsReleasedOnlyWhenListeningCreatedIt() {
        assertTrue(WakeMicRules.shouldReleaseCallProfile(true, false, true, false));
        assertTrue(WakeMicRules.shouldReleaseCallProfile(false, true, true, false));
        // It was already there before listening: probably a real call.
        assertFalse(WakeMicRules.shouldReleaseCallProfile(true, true, false, false));
        // Someone else is recording: never take their route away.
        assertFalse(WakeMicRules.shouldReleaseCallProfile(true, true, true, true));
        // Normal mode and no SCO: nothing to release.
        assertFalse(WakeMicRules.shouldReleaseCallProfile(false, false, true, false));
    }

    @Test
    public void inputNamesAreReadable() {
        assertEquals("builtinMic", WakeMicRules.inputTypeName(WakeMicRules.TYPE_BUILTIN_MIC));
        assertEquals("bluetoothSco", WakeMicRules.inputTypeName(WakeMicRules.TYPE_BLUETOOTH_SCO));
        assertEquals("none", WakeMicRules.inputTypeName(0));
        assertEquals("type99", WakeMicRules.inputTypeName(99));
    }
}
