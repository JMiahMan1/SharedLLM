package com.jarvisos.app;

import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * One run of the photo backup, without any Android in it: what is not saved yet goes to the server, newest
 * first, until nothing is left, the time is up, the phone's conditions change or the server is in trouble.
 *
 * What was sent is kept file by file ({@link Ledger}), not as "everything up to this date": photos arrive out
 * of order (a messenger's, a restored album, an album chosen later), and a date would silently pass over them.
 */
final class PhotoBackupPass {
    static final int BATCH_FILES = 20;
    static final long BATCH_BYTES = 200L * 1024 * 1024;
    /** After this many files in a row that did not get through, it is the server or the network, not the file. */
    static final int FAILURES_IN_A_ROW = 2;

    static final class Item {
        long id;
        boolean video;
        String name;
        String mime;
        String album;
        /** Size and change time as the gallery has them: an edited photo is a new file to save. */
        long size;
        long changed;
        /** Seconds. */
        long taken;
        long added;
        /** Of the bytes that are really sent, filled in by {@link Phone#measure}. */
        String sha256;
        long bytes;

        String key() {
            return (video ? "v" : "i") + id + ":" + size + ":" + changed;
        }
    }

    interface Phone {
        /** Everything the person chose, saved already or not. */
        List<Item> chosen();
        void measure(Item item) throws Exception;
        /** {@link PhotoBackupRules#WAIT_NONE} while the backup may go on. */
        String waiting();
        long now();
    }

    static final class Known {
        final int status;
        final Set<String> hashes;
        /** The largest file the server takes, 0 when it does not say. */
        final long largest;

        Known(int status, Set<String> hashes, long largest) {
            this.status = status;
            this.hashes = hashes;
            this.largest = largest;
        }
    }

    interface Server {
        Known known(List<Item> items);
        /** The HTTP status, 0 without an answer. */
        int send(Item item);
    }

    interface Ledger {
        Set<String> settled();
        /** How often each unsettled file was tried in vain. */
        Map<String, Integer> tries();
        void saved(Item item, boolean justNow);
        void refused(Item item, int status);
        void failed(Item item);
    }

    static final class Outcome {
        int saved;
        /** Time ran out with files left. */
        boolean more;
        String problem = "";
    }

    private final Phone phone;
    private final Server server;
    private final Ledger ledger;

    PhotoBackupPass(Phone phone, Server server, Ledger ledger) {
        this.phone = phone;
        this.server = server;
        this.ledger = ledger;
    }

    /** What is still to be saved: newest first, but whatever failed before goes behind the rest. */
    static List<Item> left(List<Item> chosen, Set<String> settled, Map<String, Integer> tries) {
        List<Item> out = new ArrayList<>();
        for (Item item : chosen) if (!settled.contains(item.key())) out.add(item);
        out.sort((a, b) -> {
            int byTries = Integer.compare(tries.getOrDefault(a.key(), 0), tries.getOrDefault(b.key(), 0));
            return byTries != 0 ? byTries : Long.compare(b.taken, a.taken);
        });
        return out;
    }

    Outcome run(long budgetMs) {
        Outcome out = new Outcome();
        long until = phone.now() + budgetMs;
        Iterator<Item> queue = left(phone.chosen(), ledger.settled(), ledger.tries()).iterator();
        int inARow = 0;
        while (queue.hasNext()) {
            List<Item> batch = nextBatch(queue, until);
            if (batch.isEmpty()) {
                if (phone.now() >= until) out.more = true;
                if (mustStop(until)) return out;
                continue;
            }
            Known known = server.known(batch);
            if (PhotoBackupRules.verdict(known.status) != PhotoBackupRules.Verdict.SAVED) {
                out.problem = PhotoBackupRules.problem(known.status);
                return out;
            }
            for (Item item : batch) {
                if (known.hashes.contains(item.sha256)) {
                    ledger.saved(item, false);
                    continue;
                }
                if (known.largest > 0 && item.bytes > known.largest) {
                    ledger.refused(item, 413);
                    continue;
                }
                if (mustStop(until)) {
                    out.more = phone.now() >= until;
                    return out;
                }
                int status = server.send(item);
                switch (PhotoBackupRules.verdict(status)) {
                    case SAVED:
                        ledger.saved(item, true);
                        out.saved++;
                        inARow = 0;
                        break;
                    case REFUSED:
                        ledger.refused(item, status);
                        inARow = 0;
                        break;
                    case END_PASS:
                        out.problem = PhotoBackupRules.problem(status);
                        return out;
                    default:
                        ledger.failed(item);
                        if (++inARow >= FAILURES_IN_A_ROW) {
                            out.problem = PhotoBackupRules.problem(status);
                            return out;
                        }
                }
            }
        }
        return out;
    }

    private boolean mustStop(long until) {
        return phone.now() >= until || !PhotoBackupRules.WAIT_NONE.equals(phone.waiting());
    }

    /** The next few files, read and hashed. One that cannot be read is tried again another time. */
    private List<Item> nextBatch(Iterator<Item> queue, long until) {
        List<Item> batch = new ArrayList<>();
        long bytes = 0;
        while (queue.hasNext() && batch.size() < BATCH_FILES && bytes < BATCH_BYTES && !mustStop(until)) {
            Item item = queue.next();
            try {
                phone.measure(item);
                bytes += item.bytes;
                batch.add(item);
            } catch (Exception e) {
                ledger.failed(item);
            }
        }
        return batch;
    }
}
