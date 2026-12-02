package com.jarvisos.app;

import static org.junit.Assert.assertEquals;

import org.junit.Test;

/** The per-icon unread arithmetic the 1x1 widgets print. */
public class UnreadCountsTest {

    @Test
    public void aPostCountsOnceEvenWhenTheSameNoticeIsReplaced() {
        UnreadCounts counts = new UnreadCounts();
        assertEquals(1, counts.post("section:bible", "n:11"));
        assertEquals(1, counts.post("section:bible", "n:11"));
        assertEquals(1, counts.count("section:bible"));
    }

    @Test
    public void aDismissTakesOneBack() {
        UnreadCounts counts = new UnreadCounts();
        counts.post("section:notes", "n:1");
        counts.post("section:notes", "n:2");
        assertEquals(2, counts.count("section:notes"));
        assertEquals(1, counts.dismiss("n:1"));
        assertEquals(1, counts.count("section:notes"));
        assertEquals(0, counts.dismiss("n:2"));
        assertEquals(0, counts.count("section:notes"));
    }

    @Test
    public void openingTheSectionClearsEveryNoticeThere() {
        UnreadCounts counts = new UnreadCounts();
        counts.post("section:family", "chat:a");
        counts.post("section:family", "chat:b");
        counts.clear("section:family");
        assertEquals(0, counts.count("section:family"));
        // The old keys no longer decrement a section they were cleared from.
        assertEquals(-1, counts.dismiss("chat:a"));
    }

    @Test
    public void gamesKeepTheirOwnCounts() {
        UnreadCounts counts = new UnreadCounts();
        counts.post("game:chess", "n:1");
        counts.post("game:draughts", "n:2");
        counts.post("game:chess", "n:3");
        assertEquals(2, counts.count("game:chess"));
        assertEquals(1, counts.count("game:draughts"));
        counts.clear("game:chess");
        assertEquals(0, counts.count("game:chess"));
        assertEquals(1, counts.count("game:draughts"));
    }

    @Test
    public void aNoticeThatMovesToAnotherIconMovesItsCount() {
        UnreadCounts counts = new UnreadCounts();
        counts.post("section:calendar", "n:1");
        counts.post("section:notes", "n:1");
        assertEquals(0, counts.count("section:calendar"));
        assertEquals(1, counts.count("section:notes"));
    }

    @Test
    public void theLabelIsHiddenAtZeroAndCapped() {
        assertEquals("", UnreadCounts.label(0));
        assertEquals("", UnreadCounts.label(-1));
        assertEquals("1", UnreadCounts.label(1));
        assertEquals("99", UnreadCounts.label(99));
        assertEquals("99+", UnreadCounts.label(100));
    }

    @Test
    public void aBlankPostChangesNothing() {
        UnreadCounts counts = new UnreadCounts();
        assertEquals(0, counts.post("", "n:1"));
        assertEquals(0, counts.post(null, "n:1"));
        assertEquals(0, counts.post("section:bible", ""));
        assertEquals(0, counts.count("section:bible"));
    }
}
