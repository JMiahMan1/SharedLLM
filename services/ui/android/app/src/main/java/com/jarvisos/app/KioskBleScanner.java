package com.jarvisos.app;

import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothManager;
import android.bluetooth.le.BluetoothLeScanner;
import android.bluetooth.le.ScanCallback;
import android.util.SparseArray;
import android.bluetooth.le.ScanResult;
import android.bluetooth.le.ScanSettings;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Build;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/**
 * Kiosk BLE scanner: aggregates scan results into per-address entries and flushes
 * bounded batches to a listener.
 *
 * <p>The aggregation core ({@link #onScanResult}, {@link #flush}) is pure Java and
 * unit-testable on the host. The Android radio wiring ({@link #start}, {@link #stop},
 * {@link #destroy}) is guarded for minSdk 28 and never crashes on missing Bluetooth
 * hardware, disabled Bluetooth, or missing permissions.
 */
public class KioskBleScanner {

    /** Apple company id used by iBeacon / AirTags, prioritised when the batch is capped. */
    public static final int COMPANY_ID_APPLE = 0x004C;

    /** Default flush window: at most one batch every 1500 ms. */
    private static final long FLUSH_WINDOW_MS = 1500;
    /** Maximum entries in one flushed batch. */
    private static final int MAX_BATCH_ITEMS = 64;

    /** Callback delivering flushed batches to the JS side. */
    public interface BatchListener {
        void onBatch(List<Item> items);
    }

    /** One flushed advertisement entry. */
    public static class Item {
        public final String address;
        public final int rssi;
        public final String name;
        public final Map<Integer, String> manufacturerData; // companyId -> lowercase hex
        public final Map<String, String> serviceData;       // uuid -> lowercase hex
        public final List<String> serviceUuids;
        public final Integer txPower;

        Item(String address, int rssi, String name,
             Map<Integer, String> manufacturerData, Map<String, String> serviceData,
             List<String> serviceUuids, Integer txPower) {
            this.address = address;
            this.rssi = rssi;
            this.name = name;
            this.manufacturerData = manufacturerData != null ? manufacturerData : Collections.emptyMap();
            this.serviceData = serviceData != null ? serviceData : Collections.emptyMap();
            this.serviceUuids = serviceUuids != null ? serviceUuids : Collections.emptyList();
            this.txPower = txPower;
        }
    }

    /** One address's accumulated state within the current flush window. */
    private static class Entry {
        String address;
        int rssi;
        String name;
        final Map<Integer, String> manufacturerData = new TreeMap<>();
        final Map<String, String> serviceData = new TreeMap<>();
        List<String> serviceUuids = new ArrayList<>();
        Integer txPower;
        long lastUpdateMs;
    }

    private final Map<String, Entry> entries = new LinkedHashMap<>();
    private BatchListener listener;
    private long lastFlushMs = 0;

    private BluetoothAdapter adapter;
    private BluetoothLeScanner scanner;
    private boolean scanning;

    /* ======================================================================== */
    /* Pure aggregation (testable on the host)                                  */
    /* ======================================================================== */

    /** Set the listener receiving flushed batches. */
    public void setBatchListener(BatchListener listener) {
        this.listener = listener;
    }

    /**
     * Fold one scan result into the per-address aggregation window.
     * Keeps the strongest RSSI seen so far in the window and the latest
     * name/data fields, so beacons are never dropped between flushes.
     */
    public void onScanResult(String address, Integer rssi, String name,
                             Map<Integer, byte[]> manufacturerData,
                             Map<String, byte[]> serviceData,
                             List<String> serviceUuids,
                             Integer txPower,
                             long nowMs) {
        if (address == null || address.isEmpty() || rssi == null) return;
        Entry e = entries.get(address);
        if (e == null) {
            e = new Entry();
            e.address = address;
            e.rssi = rssi;
            entries.put(address, e);
        }
        // Keep the strongest RSSI within the window.
        if (rssi > e.rssi) e.rssi = rssi;
        if (name != null && !name.isEmpty()) e.name = name;
        if (manufacturerData != null) {
            for (Map.Entry<Integer, byte[]> kv : manufacturerData.entrySet()) {
                if (kv.getKey() != null && kv.getValue() != null) {
                    e.manufacturerData.put(kv.getKey(), toHex(kv.getValue()));
                }
            }
        }
        if (serviceData != null) {
            for (Map.Entry<String, byte[]> kv : serviceData.entrySet()) {
                if (kv.getKey() != null && kv.getValue() != null) {
                    e.serviceData.put(kv.getKey(), toHex(kv.getValue()));
                }
            }
        }
        if (serviceUuids != null) e.serviceUuids = new ArrayList<>(serviceUuids);
        if (txPower != null) e.txPower = txPower;
        e.lastUpdateMs = nowMs;
    }

    /**
     * Flush at most once every {@link #FLUSH_WINDOW_MS}, capped at
     * {@link #MAX_BATCH_ITEMS} entries. When there are more devices than the cap,
     * iBeacon/Apple entries (company id 0x004C) and stronger-RSSI entries win.
     */
    public void flush(long nowMs) {
        if (listener == null) return;
        if (entries.isEmpty()) {
            lastFlushMs = nowMs;
            return;
        }
        if (nowMs - lastFlushMs < FLUSH_WINDOW_MS) return;
        List<Entry> list = new ArrayList<>(entries.values());
        list.sort(Comparator.comparingInt((Entry e) -> hasApple(e) ? 0 : 1)
                .thenComparingInt(e -> -e.rssi));
        int cap = Math.min(list.size(), MAX_BATCH_ITEMS);
        List<Item> batch = new ArrayList<>(cap);
        for (int i = 0; i < cap; i++) {
            Entry e = list.get(i);
            batch.add(new Item(e.address, e.rssi, e.name,
                    new LinkedHashMap<>(e.manufacturerData), new LinkedHashMap<>(e.serviceData),
                    new ArrayList<>(e.serviceUuids), e.txPower));
        }
        entries.clear();
        lastFlushMs = nowMs;
        try {
            listener.onBatch(batch);
        } catch (Exception e) {
            // A broken listener must not stop the scanner.
        }
    }

    /** Whether the pending batch is due for a flush (caller may call flush directly). */
    public boolean flushDue(long nowMs) {
        return nowMs - lastFlushMs >= FLUSH_WINDOW_MS;
    }

    /** Current number of addresses accumulated in the window (for tests). */
    public int entryCount() {
        return entries.size();
    }

    private static boolean hasApple(Entry e) {
        return e.manufacturerData.containsKey(COMPANY_ID_APPLE);
    }

    private static String toHex(byte[] bytes) {
        StringBuilder sb = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) {
            sb.append(Character.forDigit((b >> 4) & 0xF, 16));
            sb.append(Character.forDigit(b & 0xF, 16));
        }
        return sb.toString();
    }

    /* ======================================================================== */
    /* Android radio controller (guarded for minSdk 28)                         */
    /* ======================================================================== */

    /** Parse the optional scan mode; defaults to low power. */
    public static int scanMode(String mode) {
        if ("balanced".equalsIgnoreCase(mode)) {
            return Build.VERSION.SDK_INT >= Build.VERSION_CODES.M
                    ? ScanSettings.SCAN_MODE_BALANCED : ScanSettings.SCAN_MODE_LOW_POWER;
        }
        return ScanSettings.SCAN_MODE_LOW_POWER;
    }

    /** Whether the caller holds the Bluetooth scan permission for this API level. */
    public static boolean hasScanPermission(Context ctx) {
        if (ctx == null) return false;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            // BLUETOOTH_SCAN is a normal/runtime permission from Android 12 (API 31).
            return ctx.checkSelfPermission(android.Manifest.permission.BLUETOOTH_SCAN)
                    == PackageManager.PERMISSION_GRANTED;
        }
        // Android 9-11 (API 28-30): scans require ACCESS_FINE_LOCATION.
        return ctx.checkSelfPermission(android.Manifest.permission.ACCESS_FINE_LOCATION)
                == PackageManager.PERMISSION_GRANTED;
    }

    /** Start low-power BLE scanning. Best-effort: never throws on missing hardware/permissions. */
    public void start(Context ctx, String mode) {
        stop();
        if (ctx == null) return;
        try {
            BluetoothManager bm = (BluetoothManager) ctx.getSystemService(Context.BLUETOOTH_SERVICE);
            adapter = bm == null ? null : bm.getAdapter();
            if (adapter == null || !adapter.isEnabled()) return;
            if (!hasScanPermission(ctx)) return;
            scanner = adapter.getBluetoothLeScanner();
            if (scanner == null) return;
            ScanSettings settings = new ScanSettings.Builder()
                    .setScanMode(scanMode(mode))
                    .build();
            scanner.startScan(null, settings, scanCallback);
            scanning = true;
        } catch (SecurityException | IllegalStateException e) {
            // Permission or radio not available: keep the kiosk running as a voice-only endpoint.
            scanner = null;
            scanning = false;
        } catch (Exception e) {
            scanner = null;
            scanning = false;
        }
    }

    /** Stop scanning and release the scanner. */
    public void stop() {
        scanning = false;
        if (scanner != null) {
            try {
                scanner.stopScan(scanCallback);
            } catch (Exception e) {
                // Ignore: scanner may already be stopped.
            }
            scanner = null;
        }
        adapter = null;
    }

    /** Stop scanning (alias for destroy-time cleanup). */
    public void destroy() {
        stop();
    }

    /** Whether a scan is currently running. */
    public boolean isScanning() {
        return scanning;
    }

    private final ScanCallback scanCallback = new ScanCallback() {
        @Override
        public void onScanResult(int callbackType, ScanResult result) {
            if (result == null || result.getDevice() == null) return;
            String address = result.getDevice().getAddress();
            if (address == null) return;
            android.bluetooth.le.ScanRecord record = result.getScanRecord();
            String name = null;
            Map<Integer, byte[]> mfg = null;
            Map<String, byte[]> svc = null;
            List<String> uuids = null;
            Integer tx = null;
            if (record != null) {
                name = record.getDeviceName();
                SparseArray<byte[]> mfgArray = record.getManufacturerSpecificData();
                if (mfgArray != null) {
                    mfg = new LinkedHashMap<>();
                    for (int i = 0; i < mfgArray.size(); i++) {
                        mfg.put(mfgArray.keyAt(i), mfgArray.valueAt(i));
                    }
                }
                if (record.getServiceData() != null) {
                    svc = new LinkedHashMap<>();
                    for (Map.Entry<android.os.ParcelUuid, byte[]> kv : record.getServiceData().entrySet()) {
                        if (kv.getKey() != null) svc.put(kv.getKey().toString(), kv.getValue());
                    }
                }
                if (record.getServiceUuids() != null) {
                    uuids = new ArrayList<>();
                    for (android.os.ParcelUuid p : record.getServiceUuids()) {
                        if (p != null) uuids.add(p.toString());
                    }
                }
                tx = record.getTxPowerLevel();
            }
            KioskBleScanner.this.onScanResult(address, result.getRssi(), name, mfg, svc, uuids, tx, System.currentTimeMillis());
        }
    };
}
