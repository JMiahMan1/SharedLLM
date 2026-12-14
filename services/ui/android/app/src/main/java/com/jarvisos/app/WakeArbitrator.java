package com.jarvisos.app;

import android.content.Context;
import android.content.SharedPreferences;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;

import java.io.IOException;
import java.net.SocketException;
import java.net.UnknownHostException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.Arrays;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;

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

    /** Singleton: AssistService and KioskHardwarePlugin share one socket pair. */
    private static volatile WakeArbitrator instance;

    /** The application context used to lazily create the singleton. */
    private static volatile Context instanceContext;

    /** Obtain the shared arbitration daemon (one UDP 2330 + UDP 28930 socket pair). */
    public static WakeArbitrator getInstance(Context context) {
        WakeArbitrator inst = instance;
        if (inst == null) {
            synchronized (WakeArbitrator.class) {
                inst = instance;
                if (inst == null) {
                    inst = new WakeArbitrator(context.getApplicationContext(), null);
                    instance = inst;
                    instanceContext = context.getApplicationContext();
                }
            }
        }
        return inst;
    }

    /** Configured 32-byte mesh key (null until set). */
    private volatile byte[] netKey;
    /** Configured node name (null until set). */
    private volatile String nodeName;
    /** Node id derived from the node name (8 bytes). */
    private volatile byte[] nodeId;
    /** Persisted monotonic counter (AtomicLong so nextCtr() and verifyClaim() are race-free). */
    private final AtomicLong lastCtr = new AtomicLong(0);

    private final CopyOnWriteArrayList<Listener> listeners = new CopyOnWriteArrayList<>();
    /** The arbitration currently in progress (set while {@link #arbitrateWake} runs), or null. */
    private volatile ActiveArbitration activeArb = null;

    public interface Listener {
        void onPeerDuck(boolean active);
        void onPeerRing(String peerId, boolean ringing);
        void onPeerStop(String peerId, int stopId);
        void onPeerBeacon(String node, String ip);
    }

    /**
     * The state of a single in-flight arbitration: the claims we broadcast and a
     * flag any peer listener thread flips when it hears a stronger competing claim.
     */
    private static final class ActiveArbitration {
        final WakeArbitrationRules.KioskClaim kioskClaim;
        final WakeArbitrationRules.HmaClaim hmaClaim;
        final AtomicBoolean beaten = new AtomicBoolean(false);

        ActiveArbitration(WakeArbitrationRules.KioskClaim kioskClaim,
                          WakeArbitrationRules.HmaClaim hmaClaim) {
            this.kioskClaim = kioskClaim;
            this.hmaClaim = hmaClaim;
        }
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
        lastCtr.set(loadCtr());
        Log.i(TAG, "mesh key " + (netKey == null ? "cleared" : "configured")
                + " node=" + nodeName);
        // Open the HMA1 socket lazily when a mesh key is provisioned, but only if it
        // is not already open (avoids BindException on re-configuration).
        if (netKey != null && hmaSocket == null) openHma();
        if (netKey == null) closeHma();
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
     * Broadcast a wake claim and wait {@code windowMs} for competing claims, yielding
     * to any stronger peer claim heard during the window.
     *
     * <p>Sends 3 copies: at 0/15/30 ms on kiosk (always) and, when HMA1 is
     * configured, at 0/30/80 ms on HMA1 with {@code won=false}. While the window is
     * open the kiosk/HMA1 listener threads flip {@link ActiveArbitration#beaten} when
     * they hear a stronger competing claim; we bail early once beaten. When we win on
     * HMA1 we broadcast a final {@code won=true} T_CLAIM so peers yield to us.
     *
     * @return {@code true} when no stronger peer claim was heard (we won).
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

        final WakeArbitrationRules.KioskClaim ourKioskClaim =
                new WakeArbitrationRules.KioskClaim(nodeIdHex(), hashSeq(), norm, energyDb);

        final boolean hma = isHmaConfigured();
        final WakeArbitrationRules.HmaClaim ourHmaClaim;
        if (hma) {
            long ctr = nextCtr();
            byte[] tag = WakeArbitrationRules.signClaim(netKey, nodeIdBytes(), nodeIdBytes(),
                    ctr, kw, score, prio, false);
            ourHmaClaim = new WakeArbitrationRules.HmaClaim(
                    netKeyBytes(), nodeIdBytes(), ctr, kw, score, prio, false, tag);
        } else {
            ourHmaClaim = null;
        }

        final ActiveArbitration arb = new ActiveArbitration(ourKioskClaim, ourHmaClaim);
        activeArb = arb;
        try {
            // Kiosk: 3 copies @ 0/15/30 ms to 255.255.255.255:2330.
            sendKiosk(WakeArbitrationRules.encodeKioskClaim(
                    nodeIdHex(), hashSeq(), norm, energyDb));
            sleepMs(15);
            sendKiosk(WakeArbitrationRules.encodeKioskClaim(
                    nodeIdHex(), hashSeq(), norm, energyDb));
            sleepMs(15);
            sendKiosk(WakeArbitrationRules.encodeKioskClaim(
                    nodeIdHex(), hashSeq(), norm, energyDb));

            // HMA1: 3 copies @ 0/30/80 ms to 255.255.255.255:28930, won=false.
            if (hma && ourHmaClaim != null) {
                byte[] claim = WakeArbitrationRules.encodeClaim(
                        netKeyBytes(), nodeIdBytes(), ourHmaClaim.ctr, ourHmaClaim.kw,
                        ourHmaClaim.score, ourHmaClaim.prio, false, ourHmaClaim.tag);
                sendHma(claim);
                sleepMs(30);
                sendHma(claim);
                sleepMs(50);
                sendHma(claim);
            }

            // Wait the arbitration window, bailing early if a stronger peer claim is heard.
            long window = Math.min(windowMs, 5000);
            long deadline = SystemClock.elapsedRealtime() + window;
            while (true) {
                if (arb.beaten.get()) {
                    break;
                }
                long remaining = deadline - SystemClock.elapsedRealtime();
                if (remaining <= 0) {
                    break;
                }
                sleepMs((int) Math.min(remaining, 20));
            }
        } catch (Exception e) {
            Log.w(TAG, "arbitrate send failed: " + e.getMessage());
        } finally {
            activeArb = null;
        }

        boolean won = !arb.beaten.get();
        if (won && hma && ourHmaClaim != null) {
            // We won: broadcast won=true HMA1 T_CLAIM so peers yield to us.
            long ctr = nextCtr();
            byte[] tag = WakeArbitrationRules.signClaim(netKey, nodeIdBytes(), nodeIdBytes(),
                    ctr, kw, score, prio, true);
            byte[] wonClaim = WakeArbitrationRules.encodeClaim(
                    netKeyBytes(), nodeIdBytes(), ctr, kw, score, prio, true, tag);
            sendHma(wonClaim);
        }
        return won;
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
            // A stronger peer kiosk claim beats us: lose fast.
            ActiveArbitration arb = activeArb;
            if (arb != null && arb.kioskClaim != null
                    && WakeArbitrationRules.kioskBeaten(arb.kioskClaim, claim)) {
                arb.beaten.set(true);
            }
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
                    if (!verifyClaim(claim)) continue;
                    // Ignore our own claim: a won=true rebroadcast must not look like a loss.
                    if (!Arrays.equals(claim.id, nodeIdBytes())) {
                        // A stronger peer HMA1 claim beats us: lose fast.
                        ActiveArbitration arb = activeArb;
                        if (arb != null && arb.hmaClaim != null
                                && WakeArbitrationRules.hmaBeaten(arb.hmaClaim, claim)) {
                            arb.beaten.set(true);
                        }
                    }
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
                    if (!verifyClaim(claim)) continue;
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

    /** Close the HMA1 socket (when the mesh key is cleared). */
    private void closeHma() {
        close(hmaSocket);
        hmaSocket = null;
        if (hmaListener != null) { hmaListener.interrupt(); hmaListener = null; }
    }

    private static byte[] TO_BROADCAST_BYTES() {
        return WakeArbitrationRules.TO_BROADCAST.clone();
    }

    /** Persisted monotonic counter: next value, persisted (atomic, race-free). */
    private long nextCtr() {
        long c = lastCtr.incrementAndGet();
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

    /** Verify a signed HMA1 claim against the persisted monotonic counter (atomic). */
    private boolean verifyClaim(WakeArbitrationRules.HmaClaim claim) {
        long[] ref = { lastCtr.get() };
        boolean ok = WakeArbitrationRules.verifyClaim(claim, netKey, ref);
        if (ok) lastCtr.set(ref[0]);
        return ok;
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
