# Beloved automatic on-device backup (planned feature)

Status: planned, not built. This page designs the feature out so implementation can start from a settled shape.

## What the couple asked for

Backups of Beloved that run on their own, straight to the phone, without anyone remembering to press anything:

- **Encrypted** end to end, as everything in Beloved already is.
- **Compressed** enough that a phone keeps years of it.
- **Covering user-entered data**: notes and letters, the other person's messages and info, the couple's saved pictures, and the records the pair typed themselves.
- **Not covering generated content**: AI-written studies, highlights, art or weather are not the couple's own words and are left out. The exception is answers: if a study or similar asked questions and the couple answered, those answers are user-entered data and belong in the backup.

## What already exists (this plan builds on it, it does not replace it)

- `GET /api/private-chat/chats/<token>/export` (`services/gateway/private_chat_export.py`) streams the chat's whole folder as a tar through the nightly encrypter's own code (`write_backup` in `scripts/private_chat_backup.py`). The response is ciphertext from its first byte: the chat's data key stays sealed in the header, unwrapped only on the device by `lib/privateChatBackupCore.js`. The file includes messages (sealed), gallery entries and their blobs (sealed pictures and videos), edits and reactions, and the Beloved records.
- Restore is a finished flow: `POST /api/private-chat/restore`, `restore/have`, `restore/blobs/<id>`, `restore/records`, `restore/finish`, with id-based merging that never overwrites.
- The UI sheet (`PrivateChatBackup.tsx`) saves that file on demand and builds a standalone keepsake page that opens in a browser and asks for the chat password.
- A nightly server-side backup (`scripts/backup_databases.sh`) already encrypts each private chat to its backup public key, but that copy lives on the server, not on the couple's phones.
- Beloved record kinds (`beloved.KINDS`): profile, face, day, note, heart, prayer, devotion, idea, together, plan, goal, gratitude. Generated content (studies, highlights, art, weather) lives behind other modules (`beloved_studies`, `beloved_study_queue`) and in the UI's generated sections.

So the encryption, the format, the restore path and the server side are done. What is missing is exactly three things: it is manual, it is all-or-nothing in scope, and it stops at the download sheet instead of settling in the phone's own storage.

## The design

### 1. Scope filter: user-entered data plus related context

The export endpoint gains a scope parameter (default unchanged = everything, so the existing sheet keeps working):

- **Always in**: chat messages (both people's words, edits, reactions, read state), gallery entries and their sealed blobs (the couple's pictures and videos), and Beloved records the pair typed: note, heart, prayer, devotion, idea, together, plan, goal, gratitude, profile, day, face.
- **Out by default**: generated sections - studies, study drafts, highlights, generated art, weather digests. They are not the couple's words.
- **The answer exception**: where a generated section stores the couple's own answers (study questions answered in their own words), those answer records ride along, generated prose does not. Implementation: filter at record level - keep records whose payload is user-authored, drop records whose payload is model output.

### 2. Automatic: the phone pulls on its own

- A client-side scheduler in the Beloved shell (no server push needed): on first unlock of the day, and after every N added records (say 50), the app runs the export + save cycle silently.
- Rate safety: the server already rate-limits exports per chat per hour (`EXPORT_LIMIT` / `EXPORT_WINDOW_S`), so a misbehaving client cannot hammer it.
- The schedule state lives in the vault (encrypted), so both phones can each keep their own copy without coordination.
- Failure is silent but retried next unlock; the settings sheet shows the last completed backup and the next planned one.

### 3. Compressed: what compression means here

Sealed payloads are ciphertext; ciphertext does not compress. The honest shape:

- The tar container itself stays (it is near 1:1 on ciphertext; header overhead is tiny).
- File-name and record deduplication at the source (the restore flow's `have`-style id listing already proves ids are stable) so nothing is stored twice.
- Real bytes saved come from the scope filter (generated content dropped) and from the client skipping blobs it stored last time: incremental backups keep the last manifest (id -> blob) and send only new ids. Manifest is encrypted with the same backup key.

### 4. Storing on the phone: the one real constraint

The Android app updates over OTA bundles; OTA cannot add native plugins. Two tiers:

- **Tier A (OTA-safe, ships first)**: save through the existing download path into the phone's Downloads folder via the share/download bridge the app already uses for clips (`beloved-video-download` pattern). Automatic + encrypted, but the file lands in Downloads where other apps can see its name (content still unreadable without the password).
- **Tier B (needs an APK rebuild)**: `@capacitor/filesystem` into the app-private documents directory. Private directory, invisible to other apps, survives reinstalls only if the user keeps the app data (it does not survive uninstall). This is the proper home for the automatic copies and needs a new APK build and install - acceptable, done once.

Tier A first (no install friction), Tier B lands with the next APK that ships other native changes.

### 5. Keeping it discreet and safe

- No backup contents ever in notifications or logs; the UI shows only "last backup: date, size".
- The backup key story is unchanged: sealed to the chat's backup key, opened only by the chat password on the device. The server never sees a password, key or word.
- Restoring stays exactly the existing flow.

## Open questions for the couple (decide before building Tier B)

1. Retention: keep the last N automatic backups per phone (suggest 3) and rotate, or keep all?
2. Should the automatic copy also include the keepsake page, or only the raw backup file? (The page is larger; the raw file restores fully through the app.)
3. Study answers only, or also the generated study text when answers exist (context around the couple's own words)?

## Implementation sketch (when scheduled)

1. `private_chat_export.py`: `?scope=user` filter (record-level, tests for the answer exception).
2. `lib/belovedAutoBackup.ts`: scheduler + last-manifest incremental state + save via download bridge.
3. `PrivateChatBackup.tsx`: settings row (on/off, last run, run now).
4. Tests: scope filter (generated excluded, answers kept), scheduler triggers, manifest dedup.
