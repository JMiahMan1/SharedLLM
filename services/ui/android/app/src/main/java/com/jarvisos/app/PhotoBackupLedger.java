package com.jarvisos.app;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;

import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;

/** Which of this phone's photos and videos one person has saved, one row for each file. */
final class PhotoBackupLedger extends SQLiteOpenHelper implements PhotoBackupPass.Ledger {
    private static final int SAVED = 1;
    private static final int REFUSED = 2;
    private static final int OPEN = 0;

    private final String owner;

    PhotoBackupLedger(Context context, String owner) {
        this(context, owner, "photo_backup.db");
    }

    /** A null {@code file} keeps it in memory (tests). */
    PhotoBackupLedger(Context context, String owner, String file) {
        super(context.getApplicationContext(), file, null, 1);
        this.owner = owner;
    }

    @Override
    public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE files (owner TEXT NOT NULL, file TEXT NOT NULL, state INTEGER NOT NULL,"
                + " tries INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (owner, file))");
    }

    @Override
    public void onUpgrade(SQLiteDatabase db, int from, int to) {
        // Version 1 is the first.
    }

    @Override
    public Set<String> settled() {
        Set<String> out = new HashSet<>();
        try (Cursor c = getReadableDatabase().rawQuery("SELECT file FROM files WHERE owner=? AND state<>0", new String[]{owner})) {
            while (c.moveToNext()) out.add(c.getString(0));
        }
        return out;
    }

    @Override
    public Map<String, Integer> tries() {
        Map<String, Integer> out = new HashMap<>();
        try (Cursor c = getReadableDatabase().rawQuery("SELECT file, tries FROM files WHERE owner=? AND state=0", new String[]{owner})) {
            while (c.moveToNext()) out.put(c.getString(0), c.getInt(1));
        }
        return out;
    }

    @Override
    public void saved(PhotoBackupPass.Item item, boolean justNow) {
        write(item, SAVED, 0);
    }

    @Override
    public void refused(PhotoBackupPass.Item item, int status) {
        write(item, REFUSED, 1);
    }

    @Override
    public void failed(PhotoBackupPass.Item item) {
        Integer before = tries().get(item.key());
        write(item, OPEN, before == null ? 1 : before + 1);
    }

    int savedCount() {
        return count(SAVED);
    }

    int refusedCount() {
        return count(REFUSED);
    }

    private int count(int state) {
        try (Cursor c = getReadableDatabase().rawQuery("SELECT COUNT(*) FROM files WHERE owner=? AND state=?",
                new String[]{owner, String.valueOf(state)})) {
            return c.moveToFirst() ? c.getInt(0) : 0;
        }
    }

    private void write(PhotoBackupPass.Item item, int state, int tries) {
        ContentValues row = new ContentValues();
        row.put("owner", owner);
        row.put("file", item.key());
        row.put("state", state);
        row.put("tries", tries);
        getWritableDatabase().insertWithOnConflict("files", null, row, SQLiteDatabase.CONFLICT_REPLACE);
    }
}
