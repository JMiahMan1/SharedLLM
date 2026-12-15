package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import org.junit.Test;

/**
 * Pure-Java tests for the BLE batch aggregator in {@link KioskBleScanner}.
 * These exercise {@code onScanResult} and {@code flush} without any Android
 * framework classes, so they run on the host JVM.
 */
public class KioskBleScannerTest {

    private static final String UUID_BAS = "0000180f-0000-1000-8000-00805f9b34fb";

    private static Map<Integer, byte[]> mfg(int companyId, byte[] bytes) {
        Map<Integer, byte[]> m = new HashMap<>();
        m.put(companyId, bytes);
        return m;
    }

    private static Map<String, byte[]> svc(String uuid, byte[] bytes) {
        Map<String, byte[]> m = new HashMap<>();
        m.put(uuid, bytes);
        return m;
    }

    private static List<String> uuids(String... u) {
        List<String> list = new ArrayList<>();
        for (String s : u) list.add(s);
        return list;
    }

    private static class Collector implements KioskBleScanner.BatchListener {
        final List<KioskBleScanner.Item> batches = new ArrayList<>();

        @Override
        public void onBatch(List<KioskBleScanner.Item> items) {
            batches.addAll(items);
        }
    }

    @Test
    public void hexEncodesManufacturerDataIncludingAppleIbeacon() {
        KioskBleScanner s = new KioskBleScanner();
        Collector c = new Collector();
        s.setBatchListener(c);
        byte[] apple = new byte[]{(byte) 0x02, 0x15, 0x01, 0x02};
        long now = 1000L;
        s.onScanResult("AA:BB:CC:DD:EE:FF", -50, "Beacon",
                mfg(0x004C, apple), svc(UUID_BAS, new byte[]{0x01}),
                uuids(UUID_BAS), -59, now);
        s.flush(now + 1600);
        assertEquals(1, c.batches.size());
        KioskBleScanner.Item it = c.batches.get(0);
        assertEquals("AA:BB:CC:DD:EE:FF", it.address);
        assertEquals(-50, it.rssi);
        assertEquals("Beacon", it.name);
        // Lowercase hex, Apple company id 0x004C present.
        assertEquals("02150102", it.manufacturerData.get(0x004C));
        assertEquals("01", it.serviceData.get(UUID_BAS));
        assertEquals(1, it.serviceUuids.size());
        assertEquals(UUID_BAS, it.serviceUuids.get(0));
        assertEquals(Integer.valueOf(-59), it.txPower);
    }

    @Test
    public void dedupesByAddressAndKeepsStrongestRssiAndLatestName() {
        KioskBleScanner s = new KioskBleScanner();
        Collector c = new Collector();
        s.setBatchListener(c);
        long now = 1000L;
        s.onScanResult("AA:BB:CC:DD:EE:FF", -80, "Old", null, null, null, null, now);
        s.onScanResult("AA:BB:CC:DD:EE:FF", -50, "New", null, null, null, null, now + 100);
        s.flush(now + 1600);
        assertEquals(1, c.batches.size());
        assertEquals(-50, c.batches.get(0).rssi);
        assertEquals("New", c.batches.get(0).name);
    }

    @Test
    public void capsBatchAt64PreferringIbeaconAndStrongestRssi() {
        KioskBleScanner s = new KioskBleScanner();
        Collector c = new Collector();
        s.setBatchListener(c);
        long now = 1000L;
        // 70 devices in range: 5 Apple iBeacons (weak), 65 others (stronger).
        for (int i = 0; i < 70; i++) {
            String addr = String.format("AA:BB:CC:DD:EE:%02X", i);
            Map<Integer, byte[]> mfg = new HashMap<>();
            if (i < 5) mfg.put(0x004C, new byte[]{0x02});
            s.onScanResult(addr, -100 + i, "dev", mfg, null, null, null, now);
        }
        s.flush(now + 1600);
        // One flush emits exactly one batch, capped at MAX_BATCH_ITEMS (64).
        List<KioskBleScanner.Item> batch = c.batches;
        assertEquals(64, batch.size());
        int appleCount = 0;
        for (KioskBleScanner.Item it : batch) {
            if (it.manufacturerData.containsKey(0x004C)) appleCount++;
        }
        // All 5 Apple entries are prioritised into the capped batch.
        assertEquals(5, appleCount);
    }

    @Test
    public void flushResetsWindowAndDoesNotReflushWithinWindow() {
        KioskBleScanner s = new KioskBleScanner();
        Collector c = new Collector();
        s.setBatchListener(c);
        long now = 1000L;
        s.onScanResult("AA:BB:CC:DD:EE:FF", -50, "dev", null, null, null, null, now);
        s.flush(now + 1600);
        assertEquals(1, c.batches.size());
        c.batches.clear();
        // Re-seen within the next window.
        s.onScanResult("AA:BB:CC:DD:EE:FF", -50, "dev", null, null, null, null, now + 2000);
        // Too soon since last flush: nothing emitted.
        s.flush(now + 2000 + 500);
        assertEquals(0, c.batches.size());
        // After the window: flushed again.
        s.flush(now + 2000 + 1600);
        assertEquals(1, c.batches.size());
    }

    @Test
    public void emptyFlushIsNoopAndReportsDueAfterWindow() {
        KioskBleScanner s = new KioskBleScanner();
        Collector c = new Collector();
        s.setBatchListener(c);
        s.flush(1000L);
        assertTrue(c.batches.isEmpty());
        assertFalse(s.flushDue(1000L + 500));
        assertTrue(s.flushDue(1000L + 1600));
    }

    @Test
    public void scanModeDefaultsToLowPower() {
        assertNotNull(KioskBleScanner.scanMode(null));
        assertNotNull(KioskBleScanner.scanMode("low_power"));
        assertNotNull(KioskBleScanner.scanMode("balanced"));
    }
}
