#!/usr/bin/env bash
#
# Back up every SQLite database the household keeps.
#
# The databases under ./data are the only irreplaceable thing on this box:
# identity.db holds the family's accounts, health.db their health records and
# bible.db their notes on the readings. There was no automated backup, so a bad
# migration or a dead disk meant losing all of it.
#
# Each database is copied with SQLite's own `.backup`, which is safe while a
# service is writing (it takes a consistent snapshot rather than a raw file
# copy that could catch a half-written page). `.backup` goes in small steps and
# starts over whenever somebody else writes in between; the hub writes all the
# time, so once its database was 2 GB that copy never ended and kept a core busy
# for hours. The copy is therefore made inside one read transaction: it sees the
# database as it was at the start, however much is written meanwhile. The copies
# are tarred together and old archives are pruned.
#
# Some data is files, not databases, and is just as irreplaceable. Folders in
# BACKUP_FOLDERS (relative to ./data) are copied into the archive, except the
# private chat, which is NEVER archived in clear: its messages are ciphertext,
# but who wrote, when, how often and who has seen what is readable beside them.
# Each chat is instead written as one file, private_chat/<token>.jarvis-backup,
# encrypted to that chat's backup public key by scripts/private_chat_backup.py
# (the tar is streamed straight into the encryption; no clear copy touches the
# disk). Only the chat password opens one: scripts/open_private_chat_backup.py,
# and docs/PRIVATE_CHAT_BACKUP.md for what is in it and how to restore.
#
# The encryption needs Python's `cryptography`. It runs with the host's python3
# when that has it (BACKUP_PYTHON), otherwise inside the gateway image, which
# always has it (BACKUP_CRYPTO_IMAGE, run with no network, the data read-only
# and as this user). With neither, the private chat is left out and the run
# fails. A chat that has no backup key yet (no member has unlocked it since
# this shipped) is left out, named in the log, and the run exits 3.
#
# This file must stay executable: it lost its mode bit on 2026-11-12 and cron
# answered "Permission denied" every night for weeks while nothing noticed.
# tests/unit/test_backup_script.py checks the bit.
#
# Run it by hand:
#   ./scripts/backup_databases.sh
#
# Nightly at 03:30, keeping 14 days (add with `crontab -e`):
#   30 3 * * * /opt/SharedLLM/scripts/backup_databases.sh >> /opt/SharedLLM/data/backup.log 2>&1
#
# Environment:
#   BACKUP_DIR    where the archives go (default: <root>/data/backups)
#   BACKUP_KEEP   how many archives to keep (default: 14)
#   BACKUP_ROOT   the SharedLLM checkout (default: the script's parent directory)
#   BACKUP_FOLDERS  space-separated folders under ./data copied whole (default: private_chat,
#                   which is always encrypted per chat, never copied)
#   BACKUP_PYTHON   python3 used for the private chat's encryption (default: python3)
#   BACKUP_CRYPTO_IMAGE  image to encrypt with when BACKUP_PYTHON lacks `cryptography`
#                   (default: ghcr.io/jmiahman1/sharedllm-gateway:latest; empty: never use docker)
#
#   BACKUP_DB_TIMEOUT  seconds one database may take before its files are copied
#                   as they are (default: 1200)
#
# Exit status: 0 all good; 2 a database was copied raw (locked); 3 a private
# chat could not be backed up encrypted (no key yet, or no way to encrypt);
# 4 a raw copy of a locked database failed PRAGMA integrity_check (its files
# were caught half-written, so that archive cannot be trusted to restore it).

set -euo pipefail

ROOT="${BACKUP_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
DEST="${BACKUP_DIR:-$ROOT/data/backups}"
KEEP="${BACKUP_KEEP:-14}"
FOLDERS="${BACKUP_FOLDERS-private_chat}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
PYTHON="${BACKUP_PYTHON:-python3}"
CRYPTO_IMAGE="${BACKUP_CRYPTO_IMAGE-ghcr.io/jmiahman1/sharedllm-gateway:latest}"
ENCRYPTER="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/private_chat_backup.py"
DB_TIMEOUT="${BACKUP_DB_TIMEOUT:-1200}"
private_status=0

if ! command -v sqlite3 >/dev/null 2>&1; then
  echo "sqlite3 is not installed; cannot take a consistent copy" >&2
  exit 1
fi

mkdir -p "$DEST"
umask 077
# One run at a time: a second one would only slow both down.
exec 9>"$DEST/.lock"
if command -v flock >/dev/null 2>&1 && ! flock -n 9; then
  echo "another backup is still running; not starting a second one" >&2
  exit 1
fi
# On the disk beside the archives, not in /tmp: that is memory on many systems, and the copies
# are gigabytes. What a killed run left behind goes first (nobody else runs, see above).
rm -rf "$DEST"/.stage.*
# mktemp -d makes it mode 700; the trap removes it on every exit, failures included.
STAGE="$(mktemp -d "$DEST/.stage.XXXXXXXX")"
trap 'rm -rf "$STAGE"' EXIT

# `timeout` is not on every system (macOS); without it a copy simply has no limit.
limited() {
  if command -v timeout >/dev/null 2>&1; then timeout "$DB_TIMEOUT" "$@"; else "$@"; fi
}

# Every non-empty database under ./data except the built seed files: the USDA
# food seed and the recipe seed are generated by scripts/build_*_seed.py, so
# copying them would only make each archive 600 MB larger for nothing.
DBS=()
while IFS= read -r line; do
  DBS+=("$line")
done < <(
  find "$ROOT/data" -maxdepth 3 \
    \( -name '*.db' -o -name 'chroma.sqlite3' \) \
    ! -name '*-seed.db' ! -path "$DEST/*" -size +0 2>/dev/null | sort
)

if [ "${#DBS[@]}" -eq 0 ]; then
  echo "no databases found under $ROOT/data" >&2
  exit 1
fi

count=0
raw=()
integrity_fail=()
for db in "${DBS[@]}"; do
  name="$(basename "$(dirname "$db")")-$(basename "$db")"
  rel="$(realpath --relative-to="$ROOT" "$db" 2>/dev/null || echo "$db")"
  # Wait up to 20 s for a writer to let go before giving up on a clean copy.
  if limited sqlite3 -bail -cmd ".timeout 20000" "$db" \
    "BEGIN; SELECT count(*) FROM sqlite_master;" ".backup '$STAGE/$name'" "COMMIT;" >/dev/null; then
    count=$((count + 1))
    echo "backed up $rel"
  else
    # Some services hold their database in exclusive mode (Music Assistant's
    # auth.db), so SQLite's own copy is always refused. One locked database
    # used to abort the whole archive, so nothing was saved at all. Copy its
    # files as they are instead (the WAL too), mark the copy, keep going, and
    # still fail at the end so the log says something needs a look.
    rm -f "$STAGE/$name" "$STAGE/$name-journal"
    mkdir -p "$STAGE/raw"
    cp -p "$db" "$STAGE/raw/$name"
    for side in -wal -shm; do
      [ -f "$db$side" ] && cp -p "$db$side" "$STAGE/raw/$name$side"
    done
    raw+=("$rel")
    echo "could not take a clean copy of $rel (locked); saved its files as they are" >&2
    # Test the copy with SQLite's own integrity check. The path goes as an
    # argument to sqlite3, never inside the program text.
    if integrity_check="$(sqlite3 "$STAGE/raw/$name" "PRAGMA integrity_check;" 2>&1)"; then
      check_rc=0
    else
      check_rc=$?
    fi
    if [ "$check_rc" -eq 0 ] && [ "$integrity_check" = "ok" ]; then
      echo "  the raw copy of $rel passed PRAGMA integrity_check"
    else
      integrity_fail+=("$rel")
      echo "  the raw copy of $rel FAILED PRAGMA integrity_check (exit $check_rc): $integrity_check" >&2
    fi
  fi
done

# The private chat, one encrypted file per chat. Never a clear copy.
encrypt_private_chat() {
  local src="$1" out="$2"
  mkdir -p "$out"
  if "$PYTHON" -c 'import cryptography.hazmat.primitives.ciphers.aead' >/dev/null 2>&1; then
    "$PYTHON" "$ENCRYPTER" encrypt-all --root "$src" --out "$out"
    return
  fi
  if [ -n "$CRYPTO_IMAGE" ] && command -v docker >/dev/null 2>&1 \
    && docker image inspect "$CRYPTO_IMAGE" >/dev/null 2>&1; then
    echo "host python has no cryptography; encrypting inside $CRYPTO_IMAGE"
    docker run --rm --network none --user "$(id -u):$(id -g)" \
      -v "$src:/in:ro" -v "$out:/out" -v "$ENCRYPTER:/encrypt.py:ro" \
      --entrypoint python3 "$CRYPTO_IMAGE" /encrypt.py encrypt-all --root /in --out /out
    return
  fi
  echo "cannot encrypt the private chat: $PYTHON has no cryptography and the image ${CRYPTO_IMAGE:-(none)} is not available; it was NOT backed up" >&2
  return 3
}

folders=0
for folder in $FOLDERS; do
  src="$ROOT/data/$folder"
  # A folder that does not exist yet (a fresh install) is nothing to back up.
  [ -d "$src" ] || continue
  mkdir -p "$STAGE/folders"
  if [ "$folder" = "private_chat" ]; then
    if encrypt_private_chat "$src" "$STAGE/folders/private_chat"; then
      echo "backed up data/private_chat (encrypted per chat)"
    else
      private_status=3
      echo "data/private_chat is incomplete in this archive: see the lines above" >&2
    fi
    folders=$((folders + 1))
    continue
  fi
  cp -a "$src" "$STAGE/folders/$folder"
  folders=$((folders + 1))
  echo "backed up data/$folder"
done

ARCHIVE="$DEST/sharedllm-$STAMP.tar.gz"
tar -czf "$ARCHIVE" -C "$STAGE" .

echo "wrote $ARCHIVE ($count database(s), $folders folder(s), $(du -h "$ARCHIVE" | cut -f1))"

# Keep the newest $KEEP archives.
pruned=0
while read -r old; do
  rm -f "$old"
  pruned=$((pruned + 1))
done < <(ls -1t "$DEST"/sharedllm-*.tar.gz 2>/dev/null | tail -n "+$((KEEP + 1))")

if [ "$pruned" -gt 0 ]; then
  echo "pruned $pruned old archive(s)"
fi

echo "kept: $(ls -1 "$DEST"/sharedllm-*.tar.gz 2>/dev/null | wc -l) archive(s) in $DEST"

status=0
if [ "${#raw[@]}" -gt 0 ]; then
  echo "raw copies (locked while running): ${raw[*]}" >&2
  status=2
fi

# A raw copy that fails the integrity check is the one outcome that makes the
# archive itself untrustworthy, so it wins over the softer statuses.
if [ "${#integrity_fail[@]}" -gt 0 ]; then
  echo "raw copies that failed PRAGMA integrity_check: ${integrity_fail[*]}" >&2
  status=4
fi

if [ "$private_status" -ne 0 ]; then
  echo "the private chat was not fully backed up (encrypted); see above" >&2
  if [ "$status" -lt 3 ]; then
    status="$private_status"
  fi
fi

exit "$status"
