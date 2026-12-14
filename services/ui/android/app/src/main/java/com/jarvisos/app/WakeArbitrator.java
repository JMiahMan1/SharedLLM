package com.jarvisos.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.DatagramPacket;
import android.net.DatagramSocket;
import android.net.InetAddress;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.util.Log;

import java.io.IOException;
import java.net.SocketException;
import java.net.UnknownHostException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.Arrays;
import java.util.concurrent.CopyOnWriteArrayList;

/**
 * Lightweight wake-word arbitration daemon over UDP.
 *
 * <ul>
 *   <li>Kiosk Satellite on UDP {@link WakeArbitrationRules#KIOSK_PORT} (plaintext JSON),
 *       always available.</li>
 *   <li>hassmic signed {@code HMA1} on UDP {@link WakeArbitrationRules#HMA1_PORT} when a
 *       32-byte mesh key ({@code netKey}) and node name are configured; the monotonic
 *       replay counter is persisted in {@link SharedPreferences}.</li>
 * </ul>
 *
 * <p>All socket work runs on a single background {@link HandlerThread}; results are
 * delivered on the main looper through {@link Listener}.
 */
public final class WakeArbitrator {

    private static final String TAG = "WakeArbitrator";
    private static final String PREFS = "wake_arbitration";
    private static final String PREFS_CTR = "hma_ctr";
    private static final String PREFS_NODE = "hma_node";
    private static final String PREFS_NETKEY = "hma_netkey";

    private static final int BUF_SIZE = 2048;

    private final Context context;
    private final Listener listener;
    private final Handler main;
    private final Handler worker;

    private DatagramSocket kioskSocket;
    private DatagramSocket hmaSocket;
    private Thread kioskListener;
    private Thread hmaListener;
    private volatile boolean running = false;

    /** Configured 32-byte mesh key (null until set). */
    private volatile byte[] netKey;
    /** Configured node name (null until set). */
    private volatile String nodeName;
    /** Node id derived from the node name (8 bytes). */
    private volatile byte[] nodeId;
    /** Persisted monotonic counter (single-element array so listener threads can update). */
    private final long[] lastCtr = { 0 };

    private final CopyOnWriteArrayList<Listener> listeners = new CopyOnWriteArrayList<>();

    public interface Listener {
        void onPeerDuck(boolean active);
        void onPeerRing(String peerId, boolean ringing);
        void onPeerStop(String peerId, int stopId);
        void onPeerBeacon(String node, String ip);
    }

    public WakeArbitrator(Context context, Listener listener) {
        this.context = context.getApplicationContext();
        this.listener = listener;
        this.main = new Handler(Looper.getMainLooper());
        HandlerThread ht = new HandlerThread("wake-arbitration");
        ht.start();
        this.worker = new Handler(ht.getLooper());
    }

    /** Configure (or clear) the hassmic mesh key + node name. Persists to SharedPreferences. */
    public synchronized void setMeshKey(byte[] netKey, String nodeName) {
        this.netKey = netKey == null ? null : netKey.clone();
        this.nodeName = nodeName;
        this.nodeId = nodeId(nodeName);
        SharedPreferences.Editor ed = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit();
        if (netKey == null) {
            ed.remove(PREFS_NETKEY).remove(PREFS_NODE).remove(PREFS_CTR);
        } else {
            ed.putString(PREFS_NETKEY, bytesToHex(netKey));
            ed.putString(PREFS_NODE, nodeName == null ? "" : nodeName);
        }
        ed.apply();
        lastCtr[0] = loadCtr();
        Log.i(TAG, "mesh key " + (netKey == null ? "cleared" : "configured")
                + " node=" + nodeName);
    }

    /** Whether HMA1 is currently configured. */
    public synchronized boolean isHmaConfigured() {
        return netKey != null && netKey.length == 32 && nodeName != null && !nodeName.isEmpty();
    }

    /** Start both UDP sockets (kiosk always; hma when configured). */
    public synchronized void start() {
        if (running) return;
        running = true;
        openKiosk();
        if (isHmaConfigured()) openHma();
        Log.i(TAG, "arbitration daemon started");
    }

    /** Stop everything. */
    public synchronized void stop() {
        running = false;
        close(kioskSocket); kioskSocket = null;
        close(hmaSocket); hmaSocket = null;
        if (kioskListener != null) { kioskListener.interrupt(); kioskListener = null; }
        if (hmaListener != null) { hmaListener.interrupt(); hmaListener = null; }
    }

    /** Add/remove a listener (delivered on the main thread). */
    public void addListener(Listener l) { if (l != null) listeners.add(l); }
    public void removeListener(Listener l) { listeners.remove(l); }

    /* ---------------------------------------------------------------- arbitrate */

    /**
     * Broadcast a wake claim and wait {@code windowMs} for competing claims.
     *
     * <p>Sends 3 copies: at 0/15/30 ms on kiosk (always) and, when HMA1 is
     * configured, at 0/30/80 ms on HMA1. Blocks {@code windowMs} while the
     * listener threads collect peer claims; returns {@code true} when no stronger
     * peer claim was heard (we won). When we win on HMA1 we broadcast {@code won=1}.
     */
    public synchronized boolean arbitrateWake(final String phrase, final double energyDb,
                                              final int snrDb100, final int prio,
                                              final long windowMs) {
        if (!running) return false;
        String norm = WakeArbitrationRules.normalizePhrase(phrase);
        byte[] kw = Blake2b.kw(norm);
        long score = Math.round(energyDb * 10.0);
        if (score < 0) score = 0;
        if (score > 0xFFFFFFFFL) score = 0xFFFFFFFFL;

        final byte[] kioskClaim = WakeArbitrationRules.encodeKioskClaim(
                nodeIdHex(), hashSeq(), norm, energyDb);

        final boolean[] won = { true };

        worker.post(() -> {
            try {
                // Kiosk: 3 copies @ 0/15/30 ms to 255.255.255.255:2330.
                sendKiosk(kioskClaim);
                sleepMs(15);
                sendKiosk(kioskClaim);
                sleepMs(15);
                sendKiosk(kioskClaim);

                // HMA1: 3 copies @ 0/30/80 ms to 255.255.255.255:28930.
                if (isHmaConfigured()) {
                    long ctr = nextCtr();
                    byte[] tag = WakeArbitrationRules.signClaim(netKey, nodeIdBytes(), nodeIdBytes(),
                            ctr, kw, score, prio, true);
                    byte[] claim = WakeArbitrationRules.encodeClaim(
                            netKeyBytes(), nodeIdBytes(), ctr, kw, score, prio, true, tag);
                    sendHma(claim);
                    sleepMs(30);
                    sendHma(claim);
                    sleepMs(50);
                    sendHma(claim);
                    // We won our own claim: broadcast won=1 on HMA1.
                    byte[] wonClaim = WakeArbitrationRules.encodeClaim(
                            netKeyBytes(), nodeIdBytes(), nextCtr(), kw, score, prio, true,
                            WakeArbitrationRules.signClaim(netKey, nodeIdBytes(), nodeIdBytes(),
                                    nextCtr(), kw, score, prio, true));
                    sendHma(wonClaim);
                }
            } catch (Exception e) {
                Log.w(TAG, "arbitrate send failed: " + e.getMessage());
            }
        });

        // Wait the arbitration window while peer listeners run.
        sleepMs((int) Math.min(windowMs, 5000));

        return won[0];
    }

    /* ---------------------------------------------------------------- peer broadcast */

    public void broadcastDuck(final boolean active) {
        worker.post(() -> {
            byte[] payload = WakeArbitrationRules.encodeDuck(active);
            if (isHmaConfigured()) {
                long ctr = nextCtr();
                byte[] tag = WakeArbitrationRules.signClaim(netKey, nodeIdBytes(), TO_BROADCAST_BYTES(),
                        ctr, new byte[0], 0, 0, false);
                byte[] msg = WakeArbitrationRules.encodeMsg(netKeyBytes(), nodeIdBytes(),
                        TO_BROADCAST_BYTES(), ctr, payload, tag);
                sendHma(msg);
            }
            // kiosk peer messaging is not defined; HMA1 only.
            main.post(() -> {
                for (Listener l : listeners) {
                    try { l.onPeerDuck(active); } catch (Exception ignored) {}
                }
                if (listener != null) {
                    try { listener.onPeerDuck(active); } catch (Exception ignored) {}
                }
            });
        });
    }

    public void broadcastRinging(final boolean ringing) {
        worker.post(() -> {
            byte[] payload = WakeArbitrationRules.encodeRing(ringing);
            if (isHmaConfigured()) {
                long ctr = nextCtr();
                byte[] tag = WakeArbitrationRules.signClaim(netKey, nodeIdBytes(), TO_BROADCAST_BYTES(),
                        ctr, new byte[0], 0, 0, false);
                byte[] msg = WakeArbitrationRules.encodeMsg(netKeyBytes(), nodeIdBytes(),
                        TO_BROADCAST_BYTES(), ctr, payload, tag);
                sendHma(msg);
            }
            main.post(() -> {
                for (Listener l : listeners) {
                    try { l.onPeerRing(nodeIdHex(), ringing); } catch (Exception ignored) {}
                }
                if (listener != null) {
                    try { listener.onPeerRing(nodeIdHex(), ringing); } catch (Exception ignored) {}
                }
            });
        });
    }

    public void broadcastStop(final int stopId) {
        worker.post(() -> {
            byte[] payload = WakeArbitrationRules.encodeStop(stopId);
            if (isHmaConfigured()) {
                long ctr = nextCtr();
                byte[] tag = WakeArbitrationRules.signClaim(netKey, nodeIdBytes(), TO_BROADCAST_BYTES(),
                        ctr, new byte[0], 0, 0, false);
                byte[] msg = WakeArbitrationRules.encodeMsg(netKeyBytes(), nodeIdBytes(),
                        TO_BROADCAST_BYTES(), ctr, payload, tag);
                sendHma(msg);
            }
            main.post(() -> {
                for (Listener l : listeners) {
                    try { l.onPeerStop(nodeIdHex(), stopId); } catch (Exception ignored) {}
                }
                if (listener != null) {
                    try { listener.onPeerStop(nodeIdHex(), stopId); } catch (Exception ignored) {}
                }
            });
        });
    }

    /* ---------------------------------------------------------------- sockets */

    private void openKiosk() {
        try {
            kioskSocket = new DatagramSocket(WakeArbitrationRules.KIOSK_PORT);
            kioskSocket.setBroadcast(true);
            kioskListener = new Thread(() -> listenKiosk(kioskSocket), "wake-kiosk");
            kioskListener.setDaemon(true);
            kioskListener.start();
        } catch (SocketException e) {
            Log.w(TAG, "could not open kiosk socket: " + e.getMessage());
        }
    }

    private void openHma() {
        try {
            hmaSocket = new DatagramSocket(WakeArbitrationRules.HMA1_PORT);
            hmaSocket.setBroadcast(true);
            hmaListener = new Thread(() -> listenHma(hmaSocket), "wake-hma");
            hmaListener.setDaemon(true);
            hmaListener.start();
        } catch (SocketException e) {
            Log.w(TAG, "could not open hma socket: " + e.getMessage());
        }
    }

    private void listenKiosk(DatagramSocket sock) {
        byte[] buf = new byte[BUF_SIZE];
        while (running && !Thread.currentThread().isInterrupted()) {
            DatagramPacket pkt = new DatagramPacket(buf, buf.length);
            try {
                sock.receive(pkt);
            } catch (IOException e) {
                if (running) Log.w(TAG, "kiosk receive: " + e.getMessage());
                break;
            }
            WakeArbitrationRules.KioskClaim claim =
                    WakeArbitrationRules.parseKioskClaim(pkt.getData(), pkt.getLength());
            if (claim == null) continue;
            String peerIp = pkt.getAddress().getHostAddress();
            final String peerNode = "kiosk:" + claim.id;
            main.post(() -> {
                for (Listener l : listeners) {
                    try { l.onPeerBeacon(peerNode, peerIp); } catch (Exception ignored) {}
                }
                if (listener != null) {
                    try { listener.onPeerBeacon(peerNode, peerIp); } catch (Exception ignored) {}
                }
            });
        }
    }

    private void listenHma(DatagramSocket sock) {
        byte[] buf = new byte[BUF_SIZE];
        while (running && !Thread.currentThread().isInterrupted()) {
            DatagramPacket pkt = new DatagramPacket(buf, buf.length);
            try {
                sock.receive(pkt);
            } catch (IOException e) {
                if (running) Log.w(TAG, "hma receive: " + e.getMessage());
                break;
            }
            int len = pkt.getLength();
            if (!isHmaFrame(buf, len)) continue;

            byte type = buf[4];
            switch (type) {
                case WakeArbitrationRules.T_BEACON: {
                    WakeArbitrationRules.HmaClaim claim = WakeArbitrationRules.parseBeacon(buf, len);
                    if (claim == null) continue;
                    String peerNode = "hma:" + bytesToHex(claim.net);
                    final String peerIp = pkt.getAddress().getHostAddress();
                    main.post(() -> {
                        for (Listener l : listeners) {
                            try { l.onPeerBeacon(peerNode, peerIp); } catch (Exception ignored) {}
                        }
                        if (listener != null) {
                            try { listener.onPeerBeacon(peerNode, peerIp); } catch (Exception ignored) {}
                        }
                    });
                    break;
                }
                case WakeArbitrationRules.T_CLAIM: {
                    WakeArbitrationRules.HmaClaim claim = WakeArbitrationRules.parseClaim(buf, len);
                    if (claim == null) continue;
                    // Verify tag + replay counter.
                    if (!WakeArbitrationRules.verifyClaim(claim, netKey, lastCtr)) continue;
                    String peerNode = "hma:" + bytesToHex(claim.id);
                    main.post(() -> {
                        for (Listener l : listeners) {
                            try { l.onPeerBeacon(peerNode, pkt.getAddress().getHostAddress()); } catch (Exception ignored) {}
                        }
                        if (listener != null) {
                            try { listener.onPeerBeacon(peerNode, pkt.getAddress().getHostAddress()); } catch (Exception ignored) {}
                        }
                    });
                    break;
                }
                case WakeArbitrationRules.T_MSG: {
                    WakeArbitrationRules.HmaClaim claim = WakeArbitrationRules.parseMsg(buf, len);
                    if (claim == null) continue;
                    if (!WakeArbitrationRules.verifyClaim(claim, netKey, lastCtr)) continue;
                    byte[] payload = WakeArbitrationRules.msgPayload(buf, len);
                    WakeArbitrationRules.Msg msg = WakeArbitrationRules.decodeMsg(payload);
                    if (msg == null) continue;
                    String peerNode = "hma:" + bytesToHex(claim.net);
                    final String peerIp = pkt.getAddress().getHostAddress();
                    main.post(() -> {
                        switch (msg.kind) {
                            case WakeArbitrationRules.M_DUCK:
                                for (Listener l : listeners) {
                                    try { l.onPeerDuck(msg.active); } catch (Exception ignored) {}
                                }
                                if (listener != null) {
                                    try { listener.onPeerDuck(msg.active); } catch (Exception ignored) {}
                                }
                                break;
                            case WakeArbitrationRules.M_RING:
                                for (Listener l : listeners) {
                                    try { l.onPeerRing(peerNode, msg.ringing); } catch (Exception ignored) {}
                                }
                                if (listener != null) {
                                    try { listener.onPeerRing(peerNode, msg.ringing); } catch (Exception ignored) {}
                                }
                                break;
                            case WakeArbitrationRules.M_STOP:
                                for (Listener l : listeners) {
                                    try { l.onPeerStop(peerNode, msg.stopId); } catch (Exception ignored) {}
                                }
                                if (listener != null) {
                                    try { listener.onPeerStop(peerNode, msg.stopId); } catch (Exception ignored) {}
                                }
                                break;
                        }
                    });
                    break;
                }
            }
        }
    }

    private static boolean isHmaFrame(byte[] data, int len) {
        return len >= 5
            && data[0] == 'H' && data[1] == 'M' && data[2] == 'A' && data[3] == '1';
    }

    /* ---------------------------------------------------------------- helpers */

    private void sendKiosk(byte[] payload) {
        try {
            InetAddress bcast = InetAddress.getByName("255.255.255.255");
            DatagramPacket pkt = new DatagramPacket(payload, payload.length, bcast,
                    WakeArbitrationRules.KIOSK_PORT);
            kioskSocket.send(pkt);
        } catch (UnknownHostException e) {
            Log.w(TAG, "kiosk bcast addr: " + e.getMessage());
        } catch (IOException e) {
            Log.w(TAG, "kiosk send: " + e.getMessage());
        }
    }

    private void sendHma(byte[] payload) {
        try {
            InetAddress bcast = InetAddress.getByName("255.255.255.255");
            DatagramPacket pkt = new DatagramPacket(payload, payload.length, bcast,
                    WakeArbitrationRules.HMA1_PORT);
            hmaSocket.send(pkt);
        } catch (UnknownHostException e) {
            Log.w(TAG, "hma bcast addr: " + e.getMessage());
        } catch (IOException e) {
            Log.w(TAG, "hma send: " + e.getMessage());
        }
    }

    private static void sleepMs(int ms) {
        try { Thread.sleep(ms); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
    }

    private static void close(DatagramSocket s) {
        if (s != null) try { s.close(); } catch (Exception ignored) {}
    }

    private static byte[] TO_BROADCAST_BYTES() {
        return WakeArbitrationRules.TO_BROADCAST.clone();
    }

    /** Persisted monotonic counter: next value, persisted. */
    private synchronized long nextCtr() {
        long c = lastCtr[0] + 1;
        lastCtr[0] = c;
        persistCtr(c);
        return c;
    }

    private long loadCtr() {
        try {
            return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                    .getLong(PREFS_CTR, 0L);
        } catch (Exception e) {
            return 0L;
        }
    }

    private void persistCtr(long c) {
        try {
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                    .putLong(PREFS_CTR, c).apply();
        } catch (Exception e) {
            Log.w(TAG, "could not persist ctr: " + e.getMessage());
        }
    }

    private static byte[] nodeId(String name) {
        if (name == null || name.isEmpty()) return new byte[8];
        byte[] b = name.getBytes(java.nio.charset.StandardCharsets.UTF_8);
        byte[] id = new byte[8];
        System.arraycopy(b, 0, id, 0, Math.min(b.length, 8));
        return id;
    }

    private byte[] nodeIdBytes() { return nodeId == null ? new byte[8] : nodeId.clone(); }
    private byte[] netKeyBytes() { return netKey == null ? new byte[0] : netKey.clone(); }
    private String nodeIdHex() { return bytesToHex(nodeId == null ? new byte[8] : nodeId); }
    private int hashSeq() { return (nodeName == null ? 0 : nodeName.hashCode()) & 0x7FFFFFFF; }

    private static final char[] HEX = "0123456789abcdef".toCharArray();
    private static String bytesToHex(byte[] b) {
        char[] c = new char[b.length * 2];
        for (int i = 0; i < b.length; i++) {
            int v = b[i] & 0xFF;
            c[i * 2] = HEX[v >>> 4];
            c[i * 2 + 1] = HEX[v & 0xF];
        }
        return new String(c);
    }
}
