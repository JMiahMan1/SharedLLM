package com.jarvisos.app;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import java.nio.charset.StandardCharsets;
import java.util.Arrays;

import org.junit.Test;

/**
 * Wire-compatible wake arbitration rules (kiosk JSON UDP 2330 and hassmic HMA1
 * UDP 28930), unit-tested on the JVM.
 */
public class WakeArbitrationRulesTest {

    /* -------------------------------------------------------------- kiosk */

    @Test
    public void kiosk_claim_encodes_fixed_json_fields() {
        byte[] json = WakeArbitrationRules.encodeKioskClaim("aaaa111122223333", 7, "Hey Jarvis", -31.5);
        String s = new String(json, StandardCharsets.UTF_8);
        assertTrue(s.startsWith("{\"ks\":\"wake\",\"v\":1,\"id\":\"aaaa111122223333\",\"n\":7"));
        assertTrue(s.contains("\"p\":\"hey jarvis\""));
        assertTrue(s.contains("\"e\":-31.5"));
    }

    @Test
    public void kiosk_claim_roundtrips_and_normalizes_phrase() {
        byte[] json = WakeArbitrationRules.encodeKioskClaim("deadbeef00000001", 3, "  HEY   JARVIS  ", -25.0);
        WakeArbitrationRules.KioskClaim c = WakeArbitrationRules.parseKioskClaim(json, json.length);
        assertNotNull(c);
        assertEquals("deadbeef00000001", c.id);
        assertEquals(3, c.seq);
        assertEquals("hey jarvis", c.phrase);
        assertEquals(-25.0, c.energyDb, 0.05);
    }

    @Test
    public void kiosk_parse_rejects_invalid_payloads() {
        assertNull(WakeArbitrationRules.parseKioskClaim(new byte[0], 0));
        assertNull(WakeArbitrationRules.parseKioskClaim("not json".getBytes(StandardCharsets.UTF_8), 11));
        assertNull(WakeArbitrationRules.parseKioskClaim("{\"ks\":\"nope\"}".getBytes(StandardCharsets.UTF_8), 16));
        assertNull(WakeArbitrationRules.parseKioskClaim("{\"ks\":\"wake\",\"v\":2}".getBytes(StandardCharsets.UTF_8), 29));
        assertNull(WakeArbitrationRules.parseKioskClaim("{\"ks\":\"wake\",\"v\":1}".getBytes(StandardCharsets.UTF_8), 31));
    }

    @Test
    public void kiosk_beaten_higher_energy_wins_tie_lower_id() {
        WakeArbitrationRules.KioskClaim ours =
                new WakeArbitrationRules.KioskClaim("bbbb", 1, "hey jarvis", -30.0);
        // Higher energy beats us.
        assertTrue(WakeArbitrationRules.kioskBeaten(ours,
                new WakeArbitrationRules.KioskClaim("aaaa", 2, "hey jarvis", -29.0)));
        // Lower energy does not.
        assertFalse(WakeArbitrationRules.kioskBeaten(ours,
                new WakeArbitrationRules.KioskClaim("aaaa", 2, "hey jarvis", -31.0)));
        // Exact tie: lower id string wins.
        assertTrue(WakeArbitrationRules.kioskBeaten(ours,
                new WakeArbitrationRules.KioskClaim("aaaa", 2, "hey jarvis", -30.0)));
        assertFalse(WakeArbitrationRules.kioskBeaten(ours,
                new WakeArbitrationRules.KioskClaim("cccc", 2, "hey jarvis", -30.0)));
        // Different phrase never beats.
        assertFalse(WakeArbitrationRules.kioskBeaten(ours,
                new WakeArbitrationRules.KioskClaim("aaaa", 2, "alexa", -20.0)));
    }

    /* ------------------------------------------------------------- hma1 claim */

    private static final byte[] NET_KEY = new byte[] {
        0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15,
        16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31 };
    private static final byte[] NODE_ID = new byte[] { 1, 2, 3, 4, 5, 6, 7, 8 };
    private static final byte[] NET = new byte[] { 9, 9, 9, 9, 9, 9, 9, 9 };

    @Test
    public void hma1_claim_frame_roundtrips() {
        byte[] kw = Blake2b.kw("hey jarvis");
        long score = 3150; // -31.5 dB * 10
        byte[] tag = WakeArbitrationRules.signClaim(NET_KEY, NET, NODE_ID, 12345, kw, score, 3, true);
        byte[] frame = WakeArbitrationRules.encodeClaim(NET, NODE_ID, 12345, kw, score, 3, true, tag);

        assertEquals(WakeArbitrationRules.T_CLAIM, frame[4]);
        assertArrayEquals(NET, Arrays.copyOfRange(frame, 5, 13));
        assertArrayEquals(NODE_ID, Arrays.copyOfRange(frame, 13, 21));
        assertEquals(12345, readLongLE(frame, 21));
        assertArrayEquals(kw, Arrays.copyOfRange(frame, 29, 37));
        assertEquals(score, readIntLE(frame, 37) & 0xFFFFFFFFL);
        assertEquals(3, frame[41] & 0xFF);
        assertEquals(1, frame[42] & 0xFF);
        assertArrayEquals(tag, Arrays.copyOfRange(frame, 43, 43 + 16));

        WakeArbitrationRules.HmaClaim parsed = WakeArbitrationRules.parseClaim(frame, frame.length);
        assertNotNull(parsed);
        assertEquals(12345, parsed.ctr);
        assertEquals(score, parsed.score);
        assertEquals(3, parsed.prio);
        assertTrue(parsed.won);
        assertArrayEquals(tag, parsed.tag);
    }

    @Test
    public void hma1_tag_verification_accepts_valid_rejects_tamper() {
        byte[] kw = Blake2b.kw("hey jarvis");
        byte[] tag = WakeArbitrationRules.signClaim(NET_KEY, NET, NODE_ID, 99, kw, 1000, 2, false);
        byte[] frame = WakeArbitrationRules.encodeClaim(NET, NODE_ID, 99, kw, 1000, 2, false, tag);

        WakeArbitrationRules.HmaClaim parsed = WakeArbitrationRules.parseClaim(frame, frame.length);
        long[] lastCtr = { 0 };
        assertTrue(WakeArbitrationRules.verifyClaim(parsed, NET_KEY, lastCtr));
        assertEquals(99, lastCtr[0]);

        // Tamper the score byte: tag no longer matches.
        byte[] tampered = frame.clone();
        tampered[37] ^= 0xFF;
        WakeArbitrationRules.HmaClaim t = WakeArbitrationRules.parseClaim(tampered, tampered.length);
        assertFalse(WakeArbitrationRules.verifyClaim(t, NET_KEY, new long[] { 0 }));
    }

    @Test
    public void hma1_replay_rejection() {
        byte[] kw = Blake2b.kw("hey jarvis");
        byte[] tag = WakeArbitrationRules.signClaim(NET_KEY, NET, NODE_ID, 50, kw, 1000, 2, false);
        byte[] frame = WakeArbitrationRules.encodeClaim(NET, NODE_ID, 50, kw, 1000, 2, false, tag);
        WakeArbitrationRules.HmaClaim parsed = WakeArbitrationRules.parseClaim(frame, frame.length);

        long[] lastCtr = { 60 }; // already past 50
        assertFalse(WakeArbitrationRules.verifyClaim(parsed, NET_KEY, lastCtr));
        assertEquals(60, lastCtr[0]); // not updated on rejection

        // A strictly greater counter is accepted and advances.
        long[] lastCtr2 = { 49 };
        byte[] tag2 = WakeArbitrationRules.signClaim(NET_KEY, NET, NODE_ID, 55, kw, 1000, 2, false);
        byte[] frame2 = WakeArbitrationRules.encodeClaim(NET, NODE_ID, 55, kw, 1000, 2, false, tag2);
        WakeArbitrationRules.HmaClaim parsed2 = WakeArbitrationRules.parseClaim(frame2, frame2.length);
        assertTrue(WakeArbitrationRules.verifyClaim(parsed2, NET_KEY, lastCtr2));
        assertEquals(55, lastCtr2[0]);
    }

    @Test
    public void hma_beaten_precedence_won_prio_score_id() {
        WakeArbitrationRules.HmaClaim ours =
                new WakeArbitrationRules.HmaClaim(NET, NODE_ID, 1, new byte[8], 1000, 2, false, new byte[16]);

        // won > everything
        assertTrue(WakeArbitrationRules.hmaBeaten(ours,
                new WakeArbitrationRules.HmaClaim(NET, NODE_ID, 1, new byte[8], 9999, 9, true, new byte[16])));
        // won equal: ours wins on higher prio (2 > 1)
        assertFalse(WakeArbitrationRules.hmaBeaten(ours,
                new WakeArbitrationRules.HmaClaim(NET, NODE_ID, 1, new byte[8], 9999, 1, false, new byte[16])));

        // prio
        assertTrue(WakeArbitrationRules.hmaBeaten(ours,
                new WakeArbitrationRules.HmaClaim(NET, NODE_ID, 1, new byte[8], 1000, 5, false, new byte[16])));
        assertFalse(WakeArbitrationRules.hmaBeaten(ours,
                new WakeArbitrationRules.HmaClaim(NET, NODE_ID, 1, new byte[8], 1000, 1, false, new byte[16])));

        // score
        assertTrue(WakeArbitrationRules.hmaBeaten(ours,
                new WakeArbitrationRules.HmaClaim(NET, NODE_ID, 1, new byte[8], 2000, 2, false, new byte[16])));
        assertFalse(WakeArbitrationRules.hmaBeaten(ours,
                new WakeArbitrationRules.HmaClaim(NET, NODE_ID, 1, new byte[8], 500, 2, false, new byte[16])));

        // bytewise id tie-break: higher id wins
        byte[] higherId = NODE_ID.clone();
        higherId[0] = (byte) (NODE_ID[0] + 1);
        assertTrue(WakeArbitrationRules.hmaBeaten(ours,
                new WakeArbitrationRules.HmaClaim(NET, higherId, 1, new byte[8], 1000, 2, false, new byte[16])));
        byte[] lowerId = NODE_ID.clone();
        lowerId[0] = (byte) (NODE_ID[0] - 1);
        assertFalse(WakeArbitrationRules.hmaBeaten(ours,
                new WakeArbitrationRules.HmaClaim(NET, lowerId, 1, new byte[8], 1000, 2, false, new byte[16])));
    }

    /* -------------------------------------------------------------- T_MSG */

    @Test
    public void hma1_t_msg_codecs() {
        assertArrayEquals(new byte[] { WakeArbitrationRules.M_DUCK, 1 }, WakeArbitrationRules.encodeDuck(true));
        assertArrayEquals(new byte[] { WakeArbitrationRules.M_DUCK, 0 }, WakeArbitrationRules.encodeDuck(false));
        assertArrayEquals(new byte[] { WakeArbitrationRules.M_RING, 1 }, WakeArbitrationRules.encodeRing(true));
        assertArrayEquals(new byte[] { WakeArbitrationRules.M_RING, 0 }, WakeArbitrationRules.encodeRing(false));
        assertArrayEquals(new byte[] { WakeArbitrationRules.M_STOP, 0x01, 0x02, 0x03, 0x04 },
                WakeArbitrationRules.encodeStop(0x04030201));

        WakeArbitrationRules.Msg duck = WakeArbitrationRules.decodeMsg(new byte[] { WakeArbitrationRules.M_DUCK, 1 });
        assertEquals(WakeArbitrationRules.M_DUCK, duck.kind);
        assertTrue(duck.active);
        assertFalse(duck.ringing);
        assertEquals(0, duck.stopId);

        WakeArbitrationRules.Msg ring = WakeArbitrationRules.decodeMsg(new byte[] { WakeArbitrationRules.M_RING, 0 });
        assertEquals(WakeArbitrationRules.M_RING, ring.kind);
        assertFalse(ring.active);
        assertFalse(ring.ringing);

        WakeArbitrationRules.Msg stop = WakeArbitrationRules.decodeMsg(WakeArbitrationRules.encodeStop(42));
        assertEquals(WakeArbitrationRules.M_STOP, stop.kind);
        assertEquals(42, stop.stopId);
    }

    @Test
    public void hma1_beacon_frame_layout() {
        byte[] pub = new byte[32];
        byte[] node = new byte[] { 'n', 'o', 'd', 'e', '-', '1' };
        byte[] tag = new byte[16];
        byte[] frame = WakeArbitrationRules.encodeBeacon(pub, NET, node, 42, (byte) 1, tag);
        assertEquals(WakeArbitrationRules.T_BEACON, frame[4]);
        assertArrayEquals(pub, Arrays.copyOfRange(frame, 5, 37));
        assertArrayEquals(NET, Arrays.copyOfRange(frame, 37, 45));
        assertEquals(6, frame[45] & 0xFF);
        assertArrayEquals(node, Arrays.copyOfRange(frame, 46, 46 + 6));
        assertEquals(42, readLongLE(frame, 52));
        assertEquals(1, frame[60] & 0xFF);
        assertArrayEquals(tag, Arrays.copyOfRange(frame, 61, 77));

        WakeArbitrationRules.HmaClaim parsed = WakeArbitrationRules.parseBeacon(frame, frame.length);
        assertNotNull(parsed);
        assertEquals(42, parsed.ctr);
        assertArrayEquals(NET, parsed.net);
    }

    /* -------------------------------------------------------------- helpers */

    private static long readLongLE(byte[] b, int at) {
        return (b[at] & 0xFFL) | ((b[at + 1] & 0xFFL) << 8) | ((b[at + 2] & 0xFFL) << 16)
                | ((b[at + 3] & 0xFFL) << 24) | ((b[at + 4] & 0xFFL) << 32) | ((b[at + 5] & 0xFFL) << 40)
                | ((b[at + 6] & 0xFFL) << 48) | ((b[at + 7] & 0xFFL) << 56);
    }

    private static int readIntLE(byte[] b, int at) {
        return (b[at] & 0xFF) | ((b[at + 1] & 0xFF) << 8) | ((b[at + 2] & 0xFF) << 16) | ((b[at + 3] & 0xFF) << 24);
    }
}
