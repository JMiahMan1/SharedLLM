package com.jarvisos.app;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

/**
 * BLAKE2b (RFC 7693) vectors, verified against the official RFC test data and
 * an independent reference implementation.
 */
public class Blake2bTest {

    private static byte[] hex(String hex) {
        int len = hex.length();
        byte[] out = new byte[len / 2];
        for (int i = 0; i < len; i += 2) {
            out[i / 2] = (byte) ((Character.digit(hex.charAt(i), 16) << 4)
                    + Character.digit(hex.charAt(i + 1), 16));
        }
        return out;
    }

    @Test
    public void unkeyed_abc_matches_rfc7693_appendix_a() {
        // RFC 7693 Appendix A: BLAKE2b-512("abc").
        byte[] got = Blake2b.blake2b(null, "abc".getBytes(java.nio.charset.StandardCharsets.UTF_8), 64);
        byte[] want = hex("ba80a53f981c4d0d6a2797b69f12f6e94c212f14685ac4b74b12bb6fdbffa2d1"
                + "7d87c5392aab792dc252d5de4533cc9518d38aa8dbf1925ab92386edd4009923");
        assertArrayEquals(want, got);
    }

    @Test
    public void unkeyed_empty_matches_reference() {
        // BLAKE2b-512("") from an independent reference implementation.
        byte[] got = Blake2b.blake2b(null, new byte[0], 64);
        byte[] want = hex("786a02f742015903c6c6fd852552d272912f4740e15847618a86e217f71f5419"
                + "d25e1031afee585313896444934eb04b903a685b1448b755d56f701afe9be2ce");
        assertArrayEquals(want, got);
    }

    @Test
    public void keyed_hassmic_mac_key_matches_reference() {
        // hassmic: mac_key = BLAKE2b(net_key, "hassmic arbitration mac", 32)
        // with net_key = 0x00..0x1f independently verified against a reference.
        byte[] netKey = new byte[32];
        for (int i = 0; i < 32; i++) netKey[i] = (byte) i;
        byte[] got = Blake2b.macKey(netKey);
        assertEquals(32, got.length);
        byte[] want = hex("ad666464989298c24533490762c9eca715b139b846444ec6b76a28565f7ff5ca");
        assertArrayEquals(want, got);
    }

    @Test
    public void tag_is_first_16_bytes_of_32_byte_digest() {
        byte[] key = new byte[32];
        for (int i = 0; i < 32; i++) key[i] = (byte) (i * 3);
        byte[] msg = "arbitration message".getBytes(java.nio.charset.StandardCharsets.UTF_8);
        byte[] full = Blake2b.blake2b(key, msg, 32);
        byte[] tag = Blake2b.tag(key, msg);
        assertEquals(16, tag.length);
        assertArrayEquals(java.util.Arrays.copyOf(full, 16), tag);
    }

    @Test
    public void kw_is_8_byte_digest_of_lowercase_phrase() {
        byte[] a = Blake2b.kw("Hey Jarvis");
        byte[] b = Blake2b.kw("hey jarvis");
        assertEquals(8, a.length);
        assertArrayEquals(a, b); // case-insensitive
        assertFalse(java.util.Arrays.equals(a, Blake2b.kw("hey jarvis!")));
    }

    @Test
    public void output_length_is_clamped_to_1_64() {
        try {
            Blake2b.blake2b(null, new byte[0], 0);
            throw new AssertionError("expected IllegalArgumentException");
        } catch (IllegalArgumentException expected) {}
        try {
            Blake2b.blake2b(null, new byte[0], 65);
            throw new AssertionError("expected IllegalArgumentException");
        } catch (IllegalArgumentException expected) {}
        assertEquals(1, Blake2b.blake2b(null, new byte[0], 1).length);
        assertEquals(64, Blake2b.blake2b(null, new byte[0], 64).length);
    }

    @Test
    public void constant_time_equal() {
        assertTrue(Blake2b.constantTimeEquals(new byte[] { 1, 2, 3 }, new byte[] { 1, 2, 3 }));
        assertFalse(Blake2b.constantTimeEquals(new byte[] { 1, 2, 3 }, new byte[] { 1, 2, 4 }));
        assertFalse(Blake2b.constantTimeEquals(new byte[] { 1, 2 }, new byte[] { 1, 2, 3 }));
    }
}
