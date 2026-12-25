"""The nightly backup script: executable, and it archives the databases and the (encrypted) private chat."""

import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "backup_databases.sh"


def test_the_script_is_executable():
    # cron runs it directly; without the bit every night failed with "Permission denied".
    assert os.access(SCRIPT, os.X_OK)


@pytest.mark.skipif(shutil.which("sqlite3") is None, reason="sqlite3 not installed")
def test_it_archives_databases_and_the_private_chat_folder(tmp_path):
    root = tmp_path / "root"
    (root / "data" / "identity").mkdir(parents=True)
    with sqlite3.connect(root / "data" / "identity" / "identity.db") as db:
        db.execute("create table t (x)")
        db.execute("insert into t values (1)")
    # The private chat is encrypted per chat (tests/unit/test_private_chat_backup.py); here, an empty one.
    (root / "data" / "private_chat").mkdir(parents=True)
    dest = tmp_path / "out"
    out = subprocess.run(
        ["bash", str(SCRIPT)], capture_output=True, text=True, check=True,
        env={**os.environ, "BACKUP_ROOT": str(root), "BACKUP_DIR": str(dest), "BACKUP_PYTHON": sys.executable,
             "BACKUP_CRYPTO_IMAGE": ""},
    )
    assert "1 database(s), 1 folder(s)" in out.stdout
    (archive,) = dest.glob("sharedllm-*.tar.gz")
    with tarfile.open(archive) as tar:
        names = tar.getnames()
    assert "./identity-identity.db" in names
    assert not [n for n in names if n.startswith("./folders/private_chat/") and not n.endswith(".jarvis-backup")]


@pytest.mark.skipif(shutil.which("sqlite3") is None, reason="sqlite3 not installed")
def test_a_missing_folder_is_skipped_not_fatal(tmp_path):
    root = tmp_path / "root"
    (root / "data" / "x").mkdir(parents=True)
    with sqlite3.connect(root / "data" / "x" / "x.db") as db:
        db.execute("create table t (x)")
    out = subprocess.run(
        ["bash", str(SCRIPT)], capture_output=True, text=True, check=True,
        env={**os.environ, "BACKUP_ROOT": str(root), "BACKUP_DIR": str(tmp_path / "out")},
    )
    assert "0 folder(s)" in out.stdout


@pytest.mark.skipif(shutil.which("sqlite3") is None, reason="sqlite3 not installed")
def test_a_locked_database_is_saved_as_files_and_the_rest_still_archived(tmp_path):
    root = tmp_path / "root"
    (root / "data" / "a").mkdir(parents=True)
    (root / "data" / "b").mkdir(parents=True)
    with sqlite3.connect(root / "data" / "a" / "a.db") as db:
        db.execute("create table t (x)")
    locker = sqlite3.connect(root / "data" / "b" / "b.db", isolation_level=None)
    locker.execute("pragma locking_mode=exclusive")
    locker.execute("create table t (x)")
    locker.execute("begin exclusive")
    try:
        out = subprocess.run(
            ["bash", str(SCRIPT)], capture_output=True, text=True,
            env={**os.environ, "BACKUP_ROOT": str(root), "BACKUP_DIR": str(tmp_path / "out"),
                 "BACKUP_FOLDERS": ""},
            timeout=120,
        )
    finally:
        locker.close()
    assert out.returncode == 2
    assert "locked" in out.stderr
    # The raw copy of a healthy locked database passes the integrity check.
    assert "passed PRAGMA integrity_check" in out.stdout
    (archive,) = (tmp_path / "out").glob("sharedllm-*.tar.gz")
    with tarfile.open(archive) as tar:
        names = tar.getnames()
    assert "./a-a.db" in names
    assert "./raw/b-b.db" in names


@pytest.mark.skipif(shutil.which("sqlite3") is None, reason="sqlite3 not installed")
def test_a_fine_database_needs_no_raw_copy_and_exits_clean(tmp_path):
    root = tmp_path / "root"
    (root / "data" / "a").mkdir(parents=True)
    with sqlite3.connect(root / "data" / "a" / "a.db") as db:
        db.execute("create table t (x)")
        db.execute("insert into t values (1)")
    out = subprocess.run(
        ["bash", str(SCRIPT)], capture_output=True, text=True, check=True,
        env={**os.environ, "BACKUP_ROOT": str(root), "BACKUP_DIR": str(tmp_path / "out"),
             "BACKUP_FOLDERS": ""},
        timeout=120,
    )
    assert out.returncode == 0
    assert "raw copies" not in out.stderr
    assert "integrity" not in out.stdout + out.stderr


@pytest.mark.skipif(shutil.which("sqlite3") is None, reason="sqlite3 not installed")
def test_a_broken_database_copy_fails_the_integrity_check_and_the_run(tmp_path):
    # A file that is not a database at all: SQLite's own copy refuses it, the
    # raw copy fails PRAGMA integrity_check, and the run must end in an error.
    root = tmp_path / "root"
    (root / "data" / "a").mkdir(parents=True)
    (root / "data" / "a" / "a.db").write_bytes(b"this is not a sqlite database" * 100)
    out = subprocess.run(
        ["bash", str(SCRIPT)], capture_output=True, text=True,
        env={**os.environ, "BACKUP_ROOT": str(root), "BACKUP_DIR": str(tmp_path / "out"),
             "BACKUP_FOLDERS": ""},
        timeout=120,
    )
    assert out.returncode == 4
    assert "FAILED PRAGMA integrity_check" in out.stderr
    assert "failed PRAGMA integrity_check" in out.stderr


@pytest.mark.skipif(shutil.which("sqlite3") is None, reason="sqlite3 not installed")
def test_a_database_that_is_written_all_the_time_is_copied_once_and_whole(tmp_path):
    """The hub writes several times a second; the copy started over each time and never ended."""
    root = tmp_path / "root"
    (root / "data" / "homehub").mkdir(parents=True)
    path = root / "data" / "homehub" / "homehub.db"
    with sqlite3.connect(path) as db:
        db.execute("pragma journal_mode=wal")
        db.execute("create table history (id integer primary key, x blob)")
        db.executemany("insert into history (x) values (?)", ((os.urandom(4000),) for _ in range(20000)))
    dest = tmp_path / "out"
    # What a killed run left behind is neither archived nor kept.
    (dest / ".stage.old").mkdir(parents=True)
    (dest / ".stage.old" / "homehub-homehub.db").write_bytes(b"half")
    stop = threading.Event()

    def write():
        with sqlite3.connect(path, timeout=30) as db:
            while not stop.is_set():
                db.execute("insert into history (x) values (?)", (b"new",))
                db.commit()
                time.sleep(0.002)

    writer = threading.Thread(target=write)
    writer.start()
    try:
        out = subprocess.run(
            ["bash", str(SCRIPT)], capture_output=True, text=True, timeout=60,
            env={**os.environ, "BACKUP_ROOT": str(root), "BACKUP_DIR": str(dest), "BACKUP_DB_TIMEOUT": "30"},
        )
    finally:
        stop.set()
        writer.join()
    assert out.returncode == 0, out.stderr
    assert "1 database(s)" in out.stdout
    assert not list(dest.glob(".stage.*"))
    with tarfile.open(next(dest.glob("sharedllm-*.tar.gz"))) as tar:
        tar.extract("./homehub-homehub.db", tmp_path / "back", filter="data")
    with sqlite3.connect(tmp_path / "back" / "homehub-homehub.db") as db:
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
        assert db.execute("select count(*) from history").fetchone()[0] >= 20000
