package com.jarvisos.app;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.Arrays;
import java.util.Locale;

/**
 * Wake-word arbitration rules, wire-compatible with {@code hassmic/arb.c}.
 *
 * <p>Two modes:
 * <ul>
 *   <li>Mode 1 - Kiosk Satellite UDP {@link #KIOSK_PORT} (plaintext JSON).</li>
 *   <li>Mode 2 - hassmic signed {@code HMA1} UDP {@link #HMA1_PORT} (little-endian
 *       binary frames with BLAKE2b tags).</li>
 * </ul>
 *
 * <p>Zero {@code android.*} imports: pure Java, unit-tested on the host.
 */
public final class WakeArbitrationRules {

    /* ---- ports ---- */

    /** Kiosk Satellite plaintext-JSON wake port. */
    public static final int KIOSK_PORT = 2330;
    /** hassmic signed HMA1 port. */
    public static final int HMA1_PORT = 28930;

    /* ---- HMA1 constants ---- */

    /** HMA1 magic. */
    static final byte[] MAGIC = new byte[] { 'H', 'M', 'A', '1' };

    /** T_BEACON. */
    public static final byte T_BEACON = 1;
    /** T_CLAIM. */
    public static final byte T_CLAIM = 4;
    /** T_MSG. */
    public static final byte T_MSG = 7;

    /** T_MSG payload codecs. */
    public static final byte M_DUCK = 0x40;
    public static final byte M_RING = 0x41;
    public static final byte M_STOP = 0x42;

    /** Broadcast destination node id (8 x 0xff). */
    public static final byte[] TO_BROADCAST = new byte[] {
        (byte) 0xff, (byte) 0xff, (byte) 0xff, (byte) 0xff,
        (byte) 0xff, (byte) 0xff, (byte) 0xff, (byte) 0xff };

    /* ---- tag size ---- */

    /** BLAKE2b tag length (first 16 bytes of a 32-byte digest). */
    public static final int TAG_LEN = 16;

    /* ========================================================================
     * Mode 1 - Kiosk Satellite (plaintext JSON, UDP 2330)
     * ======================================================================== */

    /** A parsed kiosk wake claim. */
    public static final class KioskClaim {
        public final String id;      // 16-hex id
        public final int seq;        // sequence
        public final String phrase;  // lowercase, whitespace-collapsed
        public final double energyDb;// energy dB (0.1 dB precision)

        KioskClaim(String id, int seq, String phrase, double energyDb) {
            this.id = id;
            this.seq = seq;
            this.phrase = phrase;
            this.energyDb = energyDb;
        }
    }

    /**
     * Encode a kiosk claim as JSON:
     * {@code {"ks":"wake","v":1,"id":"...","n":...,"p":"...","e":...}}
     * Phrase is lowercase and whitespace-collapsed; energy uses 0.1 dB precision.
     */
    public static byte[] encodeKioskClaim(String id16Hex, int seq, String phrase, double energyDb) {
        String p = normalizePhrase(phrase);
        // One decimal = 0.1 dB precision.
        long eTenths = Math.round(energyDb * 10.0);
        String json = "{\"ks\":\"wake\",\"v\":1,\"id\":\"" + escape(id16Hex)
                + "\",\"n\":" + seq
                + ",\"p\":\"" + escape(p) + "\""
                + ",\"e\":" + (eTenths / 10.0) + "}";
        return json.getBytes(java.nio.charset.StandardCharsets.UTF_8);
    }

    /**
     * Parse a kiosk claim from raw bytes (len significant). Returns {@code null}
     * when the payload is not a valid claim. No external JSON library: the format
     * is fixed ({@code {"ks":"wake","v":1,"id":"...","n":...,"p":"...","e":...}}).
     */
    public static KioskClaim parseKioskClaim(byte[] data, int len) {
        if (data == null || len <= 0) return null;
        String s;
        try {
            s = new String(data, 0, len, java.nio.charset.StandardCharsets.UTF_8);
        } catch (Exception e) {
            return null;
        }
        s = s.trim();
        if (!s.startsWith("{") || !s.endsWith("}")) return null;
        if (!containsKey(s, "ks") || !"wake".equals(stringField(s, "ks"))) return null;
        if (intField(s, "v") != 1) return null;
        String id = stringField(s, "id");
        if (id == null || id.isEmpty()) return null;
        int seq = intField(s, "n");
        String phrase = stringField(s, "p");
        if (phrase == null) phrase = "";
        double e = doubleField(s, "e");
        return new KioskClaim(id, seq, phrase, e);
    }

    private static boolean containsKey(String s, String key) {
        return indexOfKey(s, key) >= 0;
    }

    private static int indexOfKey(String s, String key) {
        return s.indexOf("\"" + key + "\"");
    }

    private static String stringField(String s, String key) {
        int ki = indexOfKey(s, key);
        if (ki < 0) return null;
        int colon = s.indexOf(':', ki);
        if (colon < 0) return null;
        int q1 = s.indexOf('"', colon + 1);
        if (q1 < 0) return null;
        int q2 = s.indexOf('"', q1 + 1);
        if (q2 < 0) return null;
        return s.substring(q1 + 1, q2);
    }

    private static int intField(String s, String key) {
        int ki = indexOfKey(s, key);
        if (ki < 0) return 0;
        int colon = s.indexOf(':', ki);
        if (colon < 0) return 0;
        int p = colon + 1;
        while (p < s.length() && (s.charAt(p) == ' ' || s.charAt(p) == '\t')) p++;
        int start = p;
        while (p < s.length() && Character.isDigit(s.charAt(p))) p++;
        if (p == start) return 0;
        try {
            return Integer.parseInt(s.substring(start, p));
        } catch (NumberFormatException e) {
            return 0;
        }
    }

    private static double doubleField(String s, String key) {
        int ki = indexOfKey(s, key);
        if (ki < 0) return 0.0;
        int colon = s.indexOf(':', ki);
        if (colon < 0) return 0.0;
        int p = colon + 1;
        while (p < s.length() && (s.charAt(p) == ' ' || s.charAt(p) == '\t')) p++;
        int start = p;
        boolean neg = false;
        if (p < s.length() && s.charAt(p) == '-') { neg = true; p++; start = p; }
        while (p < s.length() && (Character.isDigit(s.charAt(p)) || s.charAt(p) == '.')) p++;
        if (p == start) return 0.0;
        double v = Double.parseDouble(s.substring(start, p));
        return neg ? -v : v;
    }

    /**
     * Whether {@code theirs} beats {@code ours} for the same wake phrase:
     * higher energy wins; on an exact tie the lower id string wins.
     * Returns {@code false} when the phrases differ.
     */
    public static boolean kioskBeaten(KioskClaim ours, KioskClaim theirs) {
        if (ours == null || theirs == null) return false;
        if (!ours.phrase.equals(theirs.phrase)) return false;
        if (theirs.energyDb > ours.energyDb) return true;
        if (theirs.energyDb < ours.energyDb) return false;
        // Exact tie: lower id string wins.
        return theirs.id.compareTo(ours.id) < 0;
    }

    /* ========================================================================
     * Mode 2 - hassmic signed HMA1 (UDP 28930)
     * ======================================================================== */

    /** A parsed HMA1 claim. */
    public static final class HmaClaim {
        public final byte[] net;   // 8-byte mesh key id
        public final byte[] id;    // 8-byte node id
        public final long ctr;     // replay counter
        public final byte[] kw;    // 8-byte phrase keyword
        public final long score;   // u32 LE energy-ish score
        public final int prio;     // priority
        public final boolean won;  // we won this claim
        public final byte[] tag;   // 16-byte BLAKE2b tag

        HmaClaim(byte[] net, byte[] id, long ctr, byte[] kw, long score,
                 int prio, boolean won, byte[] tag) {
            this.net = net;
            this.id = id;
            this.ctr = ctr;
            this.kw = kw;
            this.score = score;
            this.prio = prio;
            this.won = won;
            this.tag = tag;
        }
    }

    /** Framing buffer reusable across calls (thread-confined to the arbitrator). */
    static final class Frame {
        final ByteBuffer b;
        Frame(int cap) { b = ByteBuffer.allocate(cap).order(ByteOrder.LITTLE_ENDIAN); }
        void reset() { b.clear(); }
    }

    /** Encode a T_BEACON frame. */
    public static byte[] encodeBeacon(byte[] pub, byte[] net, byte[] node,
                                      long ctr, byte flags, byte[] tag) {
        Frame f = new Frame(4 + 1 + 32 + 8 + 1 + node.length + 8 + 1 + TAG_LEN);
        f.b.put(MAGIC);
        f.b.put(T_BEACON);
        f.b.put(pub);        // 32
        f.b.put(net);        // 8
        f.b.put((byte) node.length);
        f.b.put(node);       // nlen
        f.b.putLong(ctr);    // ctr[8]
        f.b.put(flags);      // flags[1]
        f.b.put(tag);        // tag[16]
        return f.b.array();
    }

    /** Encode a T_CLAIM frame. */
    public static byte[] encodeClaim(byte[] net, byte[] id, long ctr, byte[] kw,
                                     long score, int prio, boolean won, byte[] tag) {
        Frame f = new Frame(4 + 1 + 8 + 8 + 8 + 8 + 4 + 1 + 1 + TAG_LEN);
        f.b.put(MAGIC);
        f.b.put(T_CLAIM);
        f.b.put(net);     // net[8]
        f.b.put(id);      // id[8]
        f.b.putLong(ctr); // ctr[8]
        f.b.put(kw);      // kw[8]
        f.b.putInt((int) score); // score[4 LE]
        f.b.put((byte) prio);    // prio[1]
        f.b.put(won ? (byte) 1 : 0); // won[1]
        f.b.put(tag);     // tag[16]
        return f.b.array();
    }

    /** Encode a T_MSG frame (broadcast when {@code to} is {@link #TO_BROADCAST}). */
    public static byte[] encodeMsg(byte[] net, byte[] from, byte[] to, long ctr,
                                   byte[] payload, byte[] tag) {
        Frame f = new Frame(4 + 1 + 8 + 8 + 8 + 8 + 1 + payload.length + TAG_LEN);
        f.b.put(MAGIC);
        f.b.put(T_MSG);
        f.b.put(net);     // net[8]
        f.b.put(from);    // from[8]
        f.b.put(to);      // to[8]
        f.b.putLong(ctr); // ctr[8]
        f.b.put((byte) payload.length); // len[1]
        f.b.put(payload); // payload[len]
        f.b.put(tag);     // tag[16]
        return f.b.array();
    }

    /** Parse a T_BEACON frame. Returns {@code null} on malformed input. */
    public static HmaClaim parseBeacon(byte[] data, int len) {
        if (data == null || len < 4 + 1 + 32 + 8 + 1) return null;
        int at = 0;
        if (!equalsMagic(data, at)) return null; at += 4;
        if (data[at] != T_BEACON) return null; at += 1;
        // skip pub[32]
        at += 32;
        byte[] net = Arrays.copyOfRange(data, at, at + 8); at += 8;
        int nlen = data[at] & 0xFF; at += 1;
        if (len < at + nlen + 8 + 1 + TAG_LEN) return null;
        // skip node[nlen]
        at += nlen;
        long ctr = readLongLE(data, at); at += 8;
        byte flags = data[at]; at += 1;
        byte[] tag = Arrays.copyOfRange(data, at, at + TAG_LEN);
        return new HmaClaim(net, null, ctr, null, 0, 0, false, tag);
    }

    /** Parse a T_CLAIM frame. Returns {@code null} on malformed input. */
    public static HmaClaim parseClaim(byte[] data, int len) {
        if (data == null || len < 4 + 1 + 8 + 8 + 8 + 8 + 4 + 1 + 1 + TAG_LEN) return null;
        int at = 0;
        if (!equalsMagic(data, at)) return null; at += 4;
        if (data[at] != T_CLAIM) return null; at += 1;
        byte[] net = Arrays.copyOfRange(data, at, at + 8); at += 8;
        byte[] id = Arrays.copyOfRange(data, at, at + 8); at += 8;
        long ctr = readLongLE(data, at); at += 8;
        byte[] kw = Arrays.copyOfRange(data, at, at + 8); at += 8;
        long score = readIntLE(data, at) & 0xFFFFFFFFL; at += 4;
        int prio = data[at] & 0xFF; at += 1;
        boolean won = data[at] != 0; at += 1;
        byte[] tag = Arrays.copyOfRange(data, at, at + TAG_LEN);
        return new HmaClaim(net, id, ctr, kw, score, prio, won, tag);
    }

    /** Parse a T_MSG frame. Returns {@code null} on malformed input. */
    public static HmaClaim parseMsg(byte[] data, int len) {
        if (data == null || len < 4 + 1 + 8 + 8 + 8 + 8 + 1 + TAG_LEN) return null;
        int at = 0;
        if (!equalsMagic(data, at)) return null; at += 4;
        if (data[at] != T_MSG) return null; at += 1;
        byte[] net = Arrays.copyOfRange(data, at, at + 8); at += 8;
        byte[] from = Arrays.copyOfRange(data, at, at + 8); at += 8;
        byte[] to = Arrays.copyOfRange(data, at, at + 8); at += 8;
        long ctr = readLongLE(data, at); at += 8;
        int plen = data[at] & 0xFF; at += 1;
        if (len < at + plen + TAG_LEN) return null;
        byte[] payload = Arrays.copyOfRange(data, at, at + plen); at += plen;
        byte[] tag = Arrays.copyOfRange(data, at, at + TAG_LEN);
        // Return a claim-like view carrying from/payload in id/kw slots is wrong;
        // instead expose via a dedicated Msg parse below. Here we keep simple.
        return new HmaClaim(net, from, ctr, payload, 0, 0, false, tag);
    }

    /** Whether a parsed frame is a T_MSG. */
    public static boolean isMsgFrame(byte[] data, int len) {
        return len >= 5 && equalsMagic(data, 0) && data[4] == T_MSG;
    }

    /** The payload of a T_MSG frame (null when not a msg or malformed). */
    public static byte[] msgPayload(byte[] data, int len) {
        if (!isMsgFrame(data, len)) return null;
        int at = 4 + 1 + 8 + 8 + 8 + 8 + 1;
        if (len < at + 1 + TAG_LEN) return null;
        int plen = data[at] & 0xFF;
        if (len < at + 1 + plen + TAG_LEN) return null;
        return Arrays.copyOfRange(data, at + 1, at + 1 + plen);
    }

    /** Verify a claim's tag and replay counter. */
    public static boolean verifyClaim(HmaClaim claim, byte[] netKey, long[] lastCtr) {
        if (claim == null || claim.net == null || claim.tag == null || claim.tag.length < TAG_LEN)
            return false;
        byte[] macKey = Blake2b.macKey(netKey);
        // Tag covers everything before the tag field: magic+type+net+id+ctr+kw+score+prio+won.
        // Rebuild the covered bytes.
        byte[] covered = new byte[4 + 1 + 8 + 8 + 8 + 8 + 4 + 1 + 1];
        int at = 0;
        System.arraycopy(MAGIC, 0, covered, at, 4); at += 4;
        covered[at] = T_CLAIM; at += 1;
        System.arraycopy(claim.net, 0, covered, at, 8); at += 8;
        System.arraycopy(claim.id, 0, covered, at, 8); at += 8;
        writeLongLE(covered, at, claim.ctr); at += 8;
        System.arraycopy(claim.kw, 0, covered, at, 8); at += 8;
        writeIntLE(covered, at, (int) claim.score); at += 4;
        covered[at] = (byte) claim.prio; at += 1;
        covered[at] = claim.won ? (byte) 1 : 0;
        byte[] tag = Blake2b.tag(macKey, covered);
        if (!Blake2b.constantTimeEquals(tag, claim.tag)) return false;
        // Replay: ctr must be strictly greater than lastCtr.
        if (lastCtr != null) {
            if (claim.ctr <= lastCtr[0]) return false;
            lastCtr[0] = claim.ctr;
        }
        return true;
    }

    /** Sign a claim's tag given netKey and a counter. */
    public static byte[] signClaim(byte[] netKey, byte[] net, byte[] id, long ctr,
                                   byte[] kw, long score, int prio, boolean won) {
        byte[] macKey = Blake2b.macKey(netKey);
        byte[] covered = new byte[4 + 1 + 8 + 8 + 8 + 8 + 4 + 1 + 1];
        int at = 0;
        System.arraycopy(MAGIC, 0, covered, at, 4); at += 4;
        covered[at] = T_CLAIM; at += 1;
        System.arraycopy(net, 0, covered, at, 8); at += 8;
        System.arraycopy(id, 0, covered, at, 8); at += 8;
        writeLongLE(covered, at, ctr); at += 8;
        System.arraycopy(kw, 0, covered, at, 8); at += 8;
        writeIntLE(covered, at, (int) score); at += 4;
        covered[at] = (byte) prio; at += 1;
        covered[at] = won ? (byte) 1 : 0;
        return Blake2b.tag(macKey, covered);
    }

    /** Winner precedence matching {@code arb.c:630-639}: won > prio > score > bytewise id. */
    public static boolean hmaBeaten(HmaClaim ours, HmaClaim theirs) {
        if (ours == null || theirs == null) return false;
        if (theirs.won && !ours.won) return true;
        if (!theirs.won && ours.won) return false;
        if (theirs.prio != ours.prio) return theirs.prio > ours.prio;
        if (theirs.score != ours.score) return theirs.score > ours.score;
        return bytewiseIdGt(theirs.id, ours.id);
    }

    /** Whether theirs.id is bytewise greater than ours.id. */
    private static boolean bytewiseIdGt(byte[] a, byte[] b) {
        int n = Math.min(a == null ? 0 : a.length, b == null ? 0 : b.length);
        for (int i = 0; i < n; i++) {
            int va = a[i] & 0xFF;
            int vb = b[i] & 0xFF;
            if (va != vb) return va > vb;
        }
        return a != null && a.length > b.length;
    }

    /* ---- sister T_MSG payload codecs ---- */

    /** M_DUCK payload: {@code {0x40, active ? 1 : 0}}. */
    public static byte[] encodeDuck(boolean active) {
        return new byte[] { M_DUCK, (byte) (active ? 1 : 0) };
    }

    /** M_RING payload: {@code {0x41, ringing ? 1 : 0}}. */
    public static byte[] encodeRing(boolean ringing) {
        return new byte[] { M_RING, (byte) (ringing ? 1 : 0) };
    }

    /** M_STOP payload: {@code {0x42, stopId[4 LE]}}. */
    public static byte[] encodeStop(int stopId) {
        return new byte[] { M_STOP,
            (byte) (stopId & 0xFF),
            (byte) ((stopId >> 8) & 0xFF),
            (byte) ((stopId >> 16) & 0xFF),
            (byte) ((stopId >> 24) & 0xFF) };
    }

    /** Decode a T_MSG payload into kind + fields. */
    public static Msg decodeMsg(byte[] payload) {
        if (payload == null || payload.length == 0) return null;
        byte kind = payload[0];
        switch (kind) {
            case M_DUCK:
                return new Msg(kind, payload.length > 1 && payload[1] != 0, false, 0);
            case M_RING:
                return new Msg(kind, payload.length > 1 && payload[1] != 0, false, 0);
            case M_STOP:
                int stopId = 0;
                if (payload.length >= 5) {
                    stopId = (payload[1] & 0xFF) | ((payload[2] & 0xFF) << 8)
                           | ((payload[3] & 0xFF) << 16) | ((payload[4] & 0xFF) << 24);
                }
                return new Msg(kind, false, false, stopId);
            default:
                return new Msg(kind, false, false, 0);
        }
    }

    /** Decoded T_MSG payload. */
    public static final class Msg {
        public final byte kind;
        public final boolean active;   // DUCK/RING state
        public final boolean ringing;  // RING state
        public final int stopId;       // STOP id
        Msg(byte kind, boolean active, boolean ringing, int stopId) {
            this.kind = kind; this.active = active; this.ringing = ringing; this.stopId = stopId;
        }
    }

    /* ========================================================================
     * helpers
     * ======================================================================== */

    private static boolean equalsMagic(byte[] data, int at) {
        if (data == null || at + 4 > data.length) return false;
        for (int i = 0; i < 4; i++) if (data[at + i] != MAGIC[i]) return false;
        return true;
    }

    private static long readLongLE(byte[] b, int at) {
        return (b[at] & 0xFFL)
             | ((b[at + 1] & 0xFFL) << 8)
             | ((b[at + 2] & 0xFFL) << 16)
             | ((b[at + 3] & 0xFFL) << 24)
             | ((b[at + 4] & 0xFFL) << 32)
             | ((b[at + 5] & 0xFFL) << 40)
             | ((b[at + 6] & 0xFFL) << 48)
             | ((b[at + 7] & 0xFFL) << 56);
    }

    private static int readIntLE(byte[] b, int at) {
        return (b[at] & 0xFF) | ((b[at + 1] & 0xFF) << 8)
             | ((b[at + 2] & 0xFF) << 16) | ((b[at + 3] & 0xFF) << 24);
    }

    private static void writeLongLE(byte[] b, int at, long v) {
        b[at] = (byte) (v & 0xFF);
        b[at + 1] = (byte) ((v >> 8) & 0xFF);
        b[at + 2] = (byte) ((v >> 16) & 0xFF);
        b[at + 3] = (byte) ((v >> 24) & 0xFF);
        b[at + 4] = (byte) ((v >> 32) & 0xFF);
        b[at + 5] = (byte) ((v >> 40) & 0xFF);
        b[at + 6] = (byte) ((v >> 48) & 0xFF);
        b[at + 7] = (byte) ((v >> 56) & 0xFF);
    }

    private static void writeIntLE(byte[] b, int at, int v) {
        b[at] = (byte) (v & 0xFF);
        b[at + 1] = (byte) ((v >> 8) & 0xFF);
        b[at + 2] = (byte) ((v >> 16) & 0xFF);
        b[at + 3] = (byte) ((v >> 24) & 0xFF);
    }

    /** Lowercase + collapse whitespace for phrase comparison. */
    static String normalizePhrase(String phrase) {
        if (phrase == null) return "";
        String lowered = phrase.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9' ]+", " ").trim();
        return lowered.replaceAll("\\s+", " ");
    }

    /** Minimal JSON string escaping (quote, backslash, control chars). */
    static String escape(String v) {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < v.length(); i++) {
            char c = v.charAt(i);
            switch (c) {
                case '"': sb.append("\\\""); break;
                case '\\': sb.append("\\\\"); break;
                case '\b': sb.append("\\b"); break;
                case '\f': sb.append("\\f"); break;
                case '\n': sb.append("\\n"); break;
                case '\r': sb.append("\\r"); break;
                case '\t': sb.append("\\t"); break;
                default:
                    if (c < 0x20) sb.append(String.format("\\u%04x", (int) c));
                    else sb.append(c);
            }
        }
        return sb.toString();
    }

    private WakeArbitrationRules() {}
}
