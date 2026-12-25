package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** A run of the photo backup: nothing is left out, nothing is sent twice, and it knows when to stop. */
public class PhotoBackupPassTest {
    private final List<PhotoBackupPass.Item> gallery = new ArrayList<>();
    private final Set<String> settled = new HashSet<>();
    private final Map<String, Integer> tries = new HashMap<>();
    private final Set<String> known = new HashSet<>();
    private final Map<String, Integer> answers = new HashMap<>();
    private final List<String> sent = new ArrayList<>();
    private final Set<String> unreadable = new HashSet<>();
    private int knownStatus = 200;
    private long largest;
    private String waiting = "";
    private long now;
    private Runnable afterSend = () -> { };

    private PhotoBackupPass.Item photo(String name, long taken) {
        PhotoBackupPass.Item item = new PhotoBackupPass.Item();
        item.id = gallery.size() + 1;
        item.name = name;
        item.taken = taken;
        item.size = 10;
        gallery.add(item);
        return item;
    }

    private PhotoBackupPass.Outcome run() {
        sent.clear();
        PhotoBackupPass.Phone phone = new PhotoBackupPass.Phone() {
            @Override public List<PhotoBackupPass.Item> chosen() { return gallery; }
            @Override public void measure(PhotoBackupPass.Item item) throws Exception {
                if (unreadable.contains(item.name)) throw new Exception("gone");
                item.sha256 = "hash of " + item.name;
                item.bytes = item.size;
            }
            @Override public String waiting() { return waiting; }
            @Override public long now() { return now; }
        };
        PhotoBackupPass.Server server = new PhotoBackupPass.Server() {
            @Override public PhotoBackupPass.Known known(List<PhotoBackupPass.Item> items) {
                return new PhotoBackupPass.Known(knownStatus, known, largest);
            }
            @Override public int send(PhotoBackupPass.Item item) {
                sent.add(item.name);
                now += 1000;
                afterSend.run();
                return answers.getOrDefault(item.name, 200);
            }
        };
        PhotoBackupPass.Ledger ledger = new PhotoBackupPass.Ledger() {
            @Override public Set<String> settled() { return new HashSet<>(settled); }
            @Override public Map<String, Integer> tries() { return new HashMap<>(tries); }
            @Override public void saved(PhotoBackupPass.Item item, boolean justNow) { settled.add(item.key()); }
            @Override public void refused(PhotoBackupPass.Item item, int status) { settled.add(item.key()); }
            @Override public void failed(PhotoBackupPass.Item item) { tries.merge(item.key(), 1, Integer::sum); }
        };
        return new PhotoBackupPass(phone, server, ledger).run(60 * 60 * 1000);
    }

    @Test
    public void everythingGoesNewestFirstAndOnlyOnce() {
        for (int i = 0; i < 95; i++) photo("p" + i, i);
        assertEquals(95, run().saved);
        assertEquals("p94", sent.get(0));
        assertEquals("p0", sent.get(94));
        assertEquals(0, run().saved);
        assertTrue(sent.isEmpty());
    }

    @Test
    public void anOldPhotoThatArrivesLateIsNotPassedOver() {
        photo("new", 5000);
        run();
        photo("sent to me, taken years ago", 1);
        run();
        assertEquals(Arrays.asList("sent to me, taken years ago"), sent);
    }

    @Test
    public void anEditedPhotoIsSavedAgain() {
        PhotoBackupPass.Item item = photo("p", 1);
        run();
        item.changed = 99;
        assertEquals(1, run().saved);
    }

    @Test
    public void whatNextcloudHasAlreadyIsNotSent() {
        photo("a", 2);
        photo("b", 1);
        known.add("hash of a");
        run();
        assertEquals(Arrays.asList("b"), sent);
        assertEquals(2, settled.size());
    }

    @Test
    public void aFileThatFailsWaitsBehindTheOthersAndIsNeverGivenUp() {
        photo("bad", 9);
        photo("good", 1);
        answers.put("bad", 500);
        for (int i = 0; i < 9; i++) {
            run();
            assertTrue(sent.contains("bad"));
        }
        photo("next", 5);
        run();
        assertEquals(Arrays.asList("next", "bad"), sent);
        answers.clear();
        assertEquals(1, run().saved);
    }

    @Test
    public void twoFailuresInARowEndTheRunAndNothingIsLost() {
        for (int i = 0; i < 5; i++) photo("p" + i, i);
        for (int i = 0; i < 5; i++) answers.put("p" + i, i % 2 == 0 ? 0 : 429);
        PhotoBackupPass.Outcome out = run();
        assertEquals(2, sent.size());
        assertEquals(PhotoBackupRules.PROBLEM_SERVER, out.problem);
        assertTrue(settled.isEmpty());
        answers.clear();
        assertEquals(5, run().saved);
    }

    @Test
    public void aMissingAccountOrRefusedLoginEndsTheRunWithoutBlamingTheFile() {
        photo("a", 2);
        photo("b", 1);
        for (int status : new int[]{401, 403, 404, 409}) {
            answers.put("a", status);
            PhotoBackupPass.Outcome out = run();
            assertEquals(Arrays.asList("a"), sent);
            assertFalse(out.problem.isEmpty());
        }
        assertTrue(settled.isEmpty() && tries.isEmpty());
        answers.clear();
        knownStatus = 409;
        assertEquals(PhotoBackupRules.PROBLEM_NO_ACCOUNT, run().problem);
        assertTrue(sent.isEmpty());
    }

    @Test
    public void onlyAFileTheServerWillNeverTakeIsSetAside() {
        photo("huge", 3).size = 500;
        photo("odd", 2);
        photo("fine", 1);
        largest = 100;
        answers.put("odd", 415);
        assertEquals(1, run().saved);
        assertEquals(Arrays.asList("odd", "fine"), sent);
        run();
        assertTrue(sent.isEmpty());
    }

    @Test
    public void anUnreadableFileDoesNotStopTheRest() {
        for (int i = 0; i < 25; i++) unreadable.add(photo("x" + i, 100 + i).name);
        photo("fine", 1);
        assertEquals(1, run().saved);
        unreadable.clear();
        assertEquals(25, run().saved);
    }

    @Test
    public void itStopsWhenTheTimeIsUpAndSaysThatThereIsMore() {
        photo("a", 2);
        photo("b", 1);
        afterSend = () -> now += 2 * 60 * 60 * 1000;
        PhotoBackupPass.Outcome out = run();
        assertEquals(1, out.saved);
        assertTrue(out.more);
        assertFalse(run().more);
    }

    @Test
    public void leavingTheWifiStopsItBetweenTwoFiles() {
        photo("a", 2);
        photo("b", 1);
        afterSend = () -> waiting = PhotoBackupRules.WAIT_NO_WIFI;
        PhotoBackupPass.Outcome out = run();
        assertEquals(1, out.saved);
        assertFalse(out.more);
        assertTrue(run().saved == 0 && sent.isEmpty());
    }
}
