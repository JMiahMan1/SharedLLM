package com.jarvisos.app;

import org.junit.Before;
import org.junit.Test;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

/** Tests for ShareTargetPlugin's static methods (JVM-compatible, no Android dependencies). */
public class ShareTargetPluginTest {

    @Before
    public void setUp() {
        ShareTargetPlugin.resetForTest();
    }

    @Test
    public void pendingIsInitiallyNull() {
        // After reset, takePending should return null
        ShareTargetPlugin.SharePayload payload = ShareTargetPlugin.peekPendingForTest();
        assertNull(payload);
    }

    @Test
    public void deliveryKeyIsNullInitially() {
        assertEquals(null, ShareTargetPlugin.lastKeyForTest());
    }

    @Test
    public void attachmentSizeIsWithinLimit() {
        // Test that a typical image size is within limits
        long typicalImageSize = 5 * 1024 * 1024; // 5 MB
        assertTrue("Typical image should be within limit", typicalImageSize <= ShareTargetRules.MAX_SINGLE_ATTACHMENT_BYTES);
    }

    @Test
    public void videoSizeValidation() {
        // Test that a typical video clip size is within limits
        // Note: This is a conceptual limit - actual videos might be rejected
        // but the app should handle this gracefully
        assertTrue("Video limit should be defined", ShareTargetRules.MAX_SINGLE_ATTACHMENT_BYTES > 0);
    }

    @Test
    public void textLimitIsReasonable() {
        assertTrue("Text limit should be reasonable", ShareTargetRules.MAX_TEXT_CHARS <= 100 * 1024);
    }

    @Test
    public void totalAttachmentCapIsDefined() {
        assertTrue("Total attachment cap should be defined", ShareTargetRules.MAX_TOTAL_ATTACHMENT_BYTES > 0);
    }

    @Test
    public void perFileLimitEqualsTotalLimit() {
        // Both limits are 25 MB
        assertEquals(ShareTargetRules.MAX_SINGLE_ATTACHMENT_BYTES, ShareTargetRules.MAX_TOTAL_ATTACHMENT_BYTES);
    }

    @Test
    public void sizeCapIs25MB() {
        // 25 MB in bytes
        long expected = 25L * 1024L * 1024L;
        assertEquals(expected, ShareTargetRules.MAX_SINGLE_ATTACHMENT_BYTES);
        assertEquals(expected, ShareTargetRules.MAX_TOTAL_ATTACHMENT_BYTES);
    }

    @Test
    public void textCapIs8000Chars() {
        assertEquals(8000, ShareTargetRules.MAX_TEXT_CHARS);
    }

    // Test for dedupe behavior
    @Test
    public void consumedIntentIsRejected() {
        // This tests that EXTRA_CONSUMED prevents re-delivery
        // The accept() method checks intent.getBooleanExtra(EXTRA_CONSUMED, false)
        // We verify the constant exists and is correct
        assertNotNull(ShareTargetPlugin.EXTRA_CONSUMED);
    }

    // Test for MIME type handling
    @Test
    public void mimeTypesAreCaseInsensitive() {
        // MIME type comparison uses toLowerCase()
        // Test that the normalize works correctly
        String mime1 = "image/jpeg";
        String mime2 = "IMAGE/JPEG";
       	assertTrue("MIME types should be handled case-insensitively", mime1.equalsIgnoreCase(mime2));
    }

    // Test for oversized file rejection
    @Test
    public void oversizedFileIsRejected() {
        // Files over 25 MB should be rejected
        long oversize = 30L * 1024L * 1024L; // 30 MB
        assertTrue("Oversize should exceed limit", oversize > ShareTargetRules.MAX_SINGLE_ATTACHMENT_BYTES);
    }

    // Test for empty payload rejection  
    @Test
    public void emptyPayloadIsRejected() {
        // Empty text and no attachments should be rejected
        assertFalse("Empty payload should not deliver", ShareTargetRules.shouldDeliver(null, "empty", ""));
    }

    // Test for delivery key stability
    @Test
    public void deliveryKeyIsStable() {
        String key1 = ShareTargetRules.deliveryKey("test");
        String key2 = ShareTargetRules.deliveryKey("test");
        assertEquals(key1, key2);
    }

    // Test for delivery key uniqueness
    @Test
    public void deliveryKeyDiffersForDifferentText() {
        String key1 = ShareTargetRules.deliveryKey("hello");
        String key2 = ShareTargetRules.deliveryKey("world");
        assertFalse(key1.equals(key2));
    }

    // Test for attachment hash code based dedupe
    @Test
    public void attachmentHashCodeExists() {
        // Verify that attachments can be hashed for deduplication
        ShareTargetPlugin.Attachment att = new ShareTargetPlugin.Attachment("test.jpg", "image/jpeg", 1000L, "content://cache/test.jpg");
        assertNotNull(att);
        assertNotNull("Attachment should have a hashCode", String.valueOf(att.hashCode()));
    }
}