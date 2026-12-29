package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotEquals;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.junit.Before;
import org.junit.Test;

/** Shared text is untrusted: capped, plain, and never delivered twice. */
public class ShareTargetRulesTest {

    @Before
    public void setUp() {
        ShareTargetPlugin.resetForTest();
    }

    @Test
    public void plainTextIsKept() {
        assertEquals("hello world", ShareTargetRules.sanitize("hello world"));
    }

    @Test
    public void aLinkIsKeptAsPlainText() {
        String link = "https://example.com/path?q=1&x=2";
        assertEquals(link, ShareTargetRules.sanitize(link));
    }

    @Test
    public void emptyOrMissingTextIsIgnored() {
        assertNull(ShareTargetRules.sanitize(null));
        assertNull(ShareTargetRules.sanitize(""));
        assertNull(ShareTargetRules.sanitize("   \n\t  "));
    }

    @Test
    public void longTextIsCappedNotDropped() {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < ShareTargetRules.MAX_TEXT_CHARS + 500; i++) sb.append('a');
        String out = ShareTargetRules.sanitize(sb.toString());
        assertEquals(ShareTargetRules.MAX_TEXT_CHARS, out.length());
    }

    @Test
    public void textAtTheLimitIsKeptWhole() {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < ShareTargetRules.MAX_TEXT_CHARS; i++) sb.append('b');
        String exact = sb.toString();
        assertEquals(exact, ShareTargetRules.sanitize(exact));
    }

    @Test
    public void deliveryKeyIsStableForTheSameText() {
        assertEquals(ShareTargetRules.deliveryKey("hello"), ShareTargetRules.deliveryKey("hello"));
    }

    @Test
    public void deliveryKeyDiffersForDifferentText() {
        assertNotEquals(ShareTargetRules.deliveryKey("hello"), ShareTargetRules.deliveryKey("hello!"));
    }

    @Test
    public void aNewShareIsDeliveredOnce() {
        String key = ShareTargetRules.deliveryKey("hi");
        assertTrue(ShareTargetRules.shouldDeliver(null, key, "hi"));
        assertFalse("the same delivery must not be handed over twice",
                ShareTargetRules.shouldDeliver(key, key, "hi"));
    }

    @Test
    public void aDifferentShareAfterTheFirstIsDelivered() {
        String first = ShareTargetRules.deliveryKey("one");
        String second = ShareTargetRules.deliveryKey("two");
        assertTrue(ShareTargetRules.shouldDeliver(first, second, "two"));
    }

    @Test
    public void missingTextIsNeverDelivered() {
        assertFalse(ShareTargetRules.shouldDeliver(null, null, null));
        assertFalse(ShareTargetRules.shouldDeliver(null, "x", null));
    }

    // NEW TEST: shouldDeliver with attachments but no text
    @Test
    public void shouldDeliverWithAttachmentsButNoText() {
        // Create a key that represents an attachment-only share
        String attachmentKey = "attachments:" + System.currentTimeMillis();
        // shouldDeliver should return true because there are attachments
        assertTrue("Should deliver when there are attachments even without text",
                ShareTargetRules.shouldDeliver(null, attachmentKey, null));
    }

    // NEW TEST: shouldDeliver with empty text and same key should not deliver
    @Test
    public void shouldDeliverWithSameKeyAndEmptyTextShouldNotDeliver() {
        String key = ShareTargetRules.deliveryKey("test-text");
        // First delivery with text
        assertTrue(ShareTargetRules.shouldDeliver(null, key, "test-text"));
        // Second delivery with same key but empty text should not deliver
        assertFalse("Should not deliver when text is empty and key is same",
                ShareTargetRules.shouldDeliver(key, key, ""));
    }

    // Attachment size limit tests
    @Test
    public void attachmentSizeLimitIsDefined() {
        assertTrue(ShareTargetRules.MAX_SINGLE_ATTACHMENT_BYTES > 0);
        assertTrue(ShareTargetRules.MAX_SINGLE_ATTACHMENT_BYTES <= 100 * 1024 * 1024); // Reasonable max
    }

    @Test
    public void totalAttachmentSizeLimitIsDefined() {
        assertTrue(ShareTargetRules.MAX_TOTAL_ATTACHMENT_BYTES > 0);
    }

    @Test
    public void attachmentLimitsAreConsistent() {
        // Per-file limit should be reasonable
        assertTrue(ShareTargetRules.MAX_SINGLE_ATTACHMENT_BYTES >= 10 * 1024 * 1024); // At least 10MB
    }
}