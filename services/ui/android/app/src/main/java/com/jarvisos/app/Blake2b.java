package com.jarvisos.app;

/**
 * Pure-Java BLAKE2b (RFC 7693), keyed and unkeyed, arbitrary output length
 * (1..64 bytes). Zero external dependencies.
 *
 * <p>Used by the hassmic arbitration path:
 * <ul>
 *   <li>{@code mac_key = BLAKE2b(net_key, "hassmic arbitration mac", 32)}</li>
 *   <li>{@code tag = BLAKE2b(mac_key, msg, 32)[0..16]}</li>
 *   <li>{@code kw = BLAKE2b(lowercase_phrase, 8)}</li>
 * </ul>
 *
 * <p>Verified against the official RFC 7693 test vectors in {@link Blake2bTest}.
 */
public final class Blake2b {

    private Blake2b() {}

    /* ---- constants ---- */

    private static final int BLAKE2B_BLOCKBYTES = 128;
    private static final int BLAKE2B_OUTBYTES = 64;
    private static final int BLAKE2B_KEYBYTES = 64;

    private static final int ROUNDS = 12;

    private static final long[] IV = {
        0x6a09e667f3bcc908L, 0xbb67ae8584caa73bL, 0x3c6ef372fe94f82bL,
        0xa54ff53a5f1d36f1L, 0x510e527fade682d1L, 0x9b05688c2b3e6c1fL,
        0x1f83d9abfb41bd6bL, 0x5be0cd19137e2179L
    };

    private static final int[] ROT = { 32, 24, 16, 63 };

    private static final int[][] SIGMA = {
        { 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15 },
        { 14, 10, 4, 8, 9, 15, 13, 6, 1, 12, 0, 2, 11, 7, 5, 3 },
        { 11, 8, 12, 0, 5, 2, 15, 13, 10, 14, 3, 6, 7, 1, 9, 4 },
        { 7, 9, 3, 1, 13, 12, 11, 14, 2, 6, 5, 10, 4, 0, 15, 8 },
        { 9, 0, 5, 7, 2, 4, 10, 15, 14, 1, 11, 12, 6, 8, 3, 13 },
        { 2, 12, 6, 10, 0, 11, 8, 3, 4, 13, 7, 5, 15, 14, 1, 9 },
        { 12, 5, 1, 15, 14, 13, 4, 10, 0, 7, 6, 3, 9, 2, 8, 11 },
        { 13, 11, 7, 14, 12, 1, 3, 9, 5, 0, 15, 4, 8, 6, 2, 10 },
        { 6, 15, 14, 9, 11, 3, 0, 8, 12, 2, 13, 7, 1, 4, 10, 5 },
        { 10, 2, 8, 4, 7, 6, 1, 5, 15, 11, 9, 14, 3, 12, 13, 0 },
        { 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15 },
        { 14, 10, 4, 8, 9, 15, 13, 6, 1, 12, 0, 2, 11, 7, 5, 3 }
    };

    /* ---- public API ---- */

    /**
     * BLAKE2b hash: {@code out = BLAKE2b(key, input, outlen)}.
     *
     * @param key    key bytes (may be {@code null} or empty for unkeyed), max 64 bytes
     * @param input  message bytes
     * @param outlen output length in bytes, 1..64
     * @return {@code outlen} hash bytes
     */
    public static byte[] blake2b(byte[] key, byte[] input, int outlen) {
        if (outlen < 1 || outlen > BLAKE2B_OUTBYTES) throw new IllegalArgumentException("outlen");
        if (key != null && key.length > BLAKE2B_KEYBYTES) throw new IllegalArgumentException("key too long");

        byte[] k = key == null ? new byte[0] : key;
        boolean keyed = k.length > 0;

        long[] h = IV.clone();

        // Parameter block p[0] = 0x0101kknn (little-endian u64), all other p words zero.
        // (RFC 7693 section 2.5: only h[0] receives the parameter block.)
        h[0] ^= ((long) outlen & 0xFFL)
                | (((long) k.length & 0xFFL) << 8)
                | (((long) 1 & 0xFFL) << 16)   // fanout = 1
                | (((long) 1 & 0xFFL) << 24);   // depth = 1

        byte[] block = new byte[BLAKE2B_BLOCKBYTES];
        long bb = BLAKE2B_BLOCKBYTES;
        long ll = input.length;
        long kk = k.length;
        // dd = ceil(kk/bb) + ceil(ll/bb); empty unkeyed message still has one block.
        long dd;
        if (kk == 0 && ll == 0) dd = 1;
        else dd = (kk + bb - 1) / bb + (ll + bb - 1) / bb;

        // Process each padded block exactly as RFC 7693 section 3.3.
        long blockIdx = 0;
        while (blockIdx < dd) {
            // Zero the block (padding).
            for (int i = 0; i < block.length; i++) block[i] = 0;
            if (blockIdx == 0 && keyed) {
                // d[0] = key padded to a full block.
                System.arraycopy(k, 0, block, 0, (int) Math.min(kk, bb));
            } else {
                // d[blockIdx - (keyed?1:0)] = input chunk.
                long inBlockIdx = blockIdx - (keyed ? 1 : 0);
                long inStart = inBlockIdx * bb;
                int take = (int) Math.min(bb, ll - inStart);
                System.arraycopy(input, (int) inStart, block, 0, take);
            }
            boolean isFinal = (blockIdx == dd - 1);
            long t;
            if (isFinal) {
                t = keyed ? (ll + bb) : ll;  // final block offset
            } else {
                t = (blockIdx + 1) * bb;
            }
            compress(h, block, t, isFinal);
            blockIdx++;
        }

        byte[] out = new byte[outlen];
        int copied = 0;
        for (int i = 0; i < 8 && copied < outlen; i++) {
            long v = h[i];
            for (int j = 0; j < 8 && copied < outlen; j++) {
                out[copied++] = (byte) (v >>> (8 * j));
            }
        }
        return out;
    }

    /* ---- compression function ---- */

    private static void compress(long[] h, byte[] block, long t, boolean lastBlock) {
        // block is a full 128-byte padded block: 16 little-endian u64 words.
        long[] m = new long[16];
        for (int i = 0; i < 16; i++) {
            int off = i * 8;
            m[i] = (block[off] & 0xFFL)
                 | ((block[off + 1] & 0xFFL) << 8)
                 | ((block[off + 2] & 0xFFL) << 16)
                 | ((block[off + 3] & 0xFFL) << 24)
                 | ((block[off + 4] & 0xFFL) << 32)
                 | ((block[off + 5] & 0xFFL) << 40)
                 | ((block[off + 6] & 0xFFL) << 48)
                 | ((block[off + 7] & 0xFFL) << 56);
        }

        long[] v = new long[16];
        for (int i = 0; i < 8; i++) v[i] = h[i];
        for (int i = 0; i < 8; i++) v[8 + i] = IV[i];

        v[12] ^= t;                    // low word of the offset counter
        v[13] ^= (t >>> 32);           // high word
        if (lastBlock) v[14] = ~v[14]; // final block flag

        for (int r = 0; r < ROUNDS; r++) {
            mixRound(v, m, r);
        }

        for (int i = 0; i < 8; i++) {
            h[i] ^= v[i] ^ v[8 + i];
        }
    }

    /** One full BLAKE2b round (16 G mixings). */
    private static void mixRound(long[] v, long[] m, int r) {
        int[] sig = SIGMA[r];
        // The standard sequence: 8 column mixings then 8 diagonal mixings,
        // each using two consecutive sigma words.
        // Column mixings:
        G(v, 0, 4, 8, 12, m[sig[0]],  m[sig[1]]);
        G(v, 1, 5, 9,  13, m[sig[2]],  m[sig[3]]);
        G(v, 2, 6, 10, 14, m[sig[4]],  m[sig[5]]);
        G(v, 3, 7, 11, 15, m[sig[6]],  m[sig[7]]);
        // Diagonal mixings:
        G(v, 0, 5, 10, 15, m[sig[8]],  m[sig[9]]);
        G(v, 1, 6, 11, 12, m[sig[10]], m[sig[11]]);
        G(v, 2, 7, 8,  13, m[sig[12]], m[sig[13]]);
        G(v, 3, 4, 9,  14, m[sig[14]], m[sig[15]]);
    }

    private static void G(long[] v, int a, int b, int c, int d, long x, long y) {
        v[a] = v[a] + v[b] + x;
        v[d] = rotr64(v[d] ^ v[a], 32);
        v[c] = v[c] + v[d];
        v[b] = rotr64(v[b] ^ v[c], 24);
        v[a] = v[a] + v[b] + y;
        v[d] = rotr64(v[d] ^ v[a], 16);
        v[c] = v[c] + v[d];
        v[b] = rotr64(v[b] ^ v[c], 63);
    }

    /** Cyclic right rotation of a 64-bit word. */
    private static long rotr64(long x, int r) {
        return (x >>> r) | (x << (64 - r));
    }

    /* ---- hassmic helpers ---- */

    /** mac_key = BLAKE2b(net_key, "hassmic arbitration mac", 32). */
    public static byte[] macKey(byte[] netKey) {
        return blake2b(netKey, "hassmic arbitration mac".getBytes(java.nio.charset.StandardCharsets.UTF_8), 32);
    }

    /** tag = BLAKE2b(mac_key, msg, 32)[0..16]. */
    public static byte[] tag(byte[] macKey, byte[] msg) {
        byte[] full = blake2b(macKey, msg, 32);
        byte[] t = new byte[16];
        System.arraycopy(full, 0, t, 0, 16);
        return t;
    }

    /** kw = BLAKE2b(lowercase_phrase, 8). */
    public static byte[] kw(String phrase) {
        return blake2b(null, phrase.toLowerCase(java.util.Locale.ROOT).getBytes(java.nio.charset.StandardCharsets.UTF_8), 8);
    }

    /** Constant-time equality check. */
    public static boolean constantTimeEquals(byte[] a, byte[] b) {
        if (a == null || b == null || a.length != b.length) return false;
        int r = 0;
        for (int i = 0; i < a.length; i++) r |= a[i] ^ b[i];
        return r == 0;
    }
}
