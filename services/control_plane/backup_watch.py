"""Watching the host's database backups from inside the container.

The nightly backup runs on the host (cron, ``scripts/backup_databases.sh``);
the container cannot run it (its image has no ``sqlite3``), so this module
only *looks* at the newest archive the container can see. Compose mounts
``./data`` read-only at ``/hostfs/data``, so the host's ``data/backups``
folder is ``/hostfs/data/backups`` here (docker-compose.yml, control_plane
volumes). Once a day, and 5 minutes after start, it checks that newest
archive and tells the admins (category ``admin``, to ``@admins``;
docs/PUSH.md, as disk_alerts.py does) when

- it cannot be seen (folder or archives missing),
- it is older than 26 hours, or
- it is less than half as big as the one before.

Admins hear once per problem and again only when it was fine in between.
"""
from __future__ import annotations

import glob
import logging
import os
import time
from typing import Any

from services.control_plane.admin_notice import notify_admins

log = logging.getLogger("control_plane.backup_watch")

#: How often the archive is checked (seconds); default 24h.
CHECK_SECONDS = int(os.getenv("BACKUP_WATCH_INTERVAL", "86400"))
#: First check this long after start (seconds); default 5 minutes.
FIRST_CHECK_SECONDS = int(os.getenv("BACKUP_WATCH_FIRST_CHECK_SECONDS", "300"))
#: An archive older than this is stale (seconds); default 26h.
MAX_AGE_SECONDS = int(os.getenv("BACKUP_WATCH_MAX_AGE_SECONDS", str(26 * 3600)))
#: The newest archive must be at least this fraction of the one before.
MIN_SIZE_FRACTION = 0.5
#: Where the host's backups are inside the container (docker-compose.yml).
DEFAULT_ARCHIVE_DIR = "/hostfs/data/backups"
#: Admin > Storage, where the backups live.
DASHBOARD_SECTION = "storage"


def archive_dir() -> str:
    return os.getenv("BACKUP_WATCH_DIR", DEFAULT_ARCHIVE_DIR).strip() or DEFAULT_ARCHIVE_DIR


def newest_archives(directory: str, limit: int = 2) -> list[tuple[str, float, int]]:
    """The newest archives as (path, mtime, size), newest first; [] when none."""
    found = glob.glob(os.path.join(directory, "sharedllm-*.tar.gz"))
    stats = []
    for path in found:
        try:
            st = os.stat(path)
        except OSError:
            continue
        stats.append((path, st.st_mtime, st.st_size))
    stats.sort(key=lambda item: item[1], reverse=True)
    return stats[:limit]


def problems(directory: str, now: float) -> list[tuple[str, str]]:
    """(stable key, short reason) for what is wrong with the newest archive;
    [] when fine."""
    archives = newest_archives(directory, limit=2)
    if not archives:
        return [("missing", "cannot be seen")]
    _path, mtime, size = archives[0]
    issues = []
    if now - mtime > MAX_AGE_SECONDS:
        issues.append(("stale", "older than 26 hours"))
    if len(archives) > 1 and size < MIN_SIZE_FRACTION * archives[1][2]:
        issues.append(("small", "less than half as big as the one before"))
    return issues


def transitions(alerted: set[str], directory: str, now: float) -> list[dict[str, Any]]:
    """Notices for problems that just appeared or just cleared; updates ``alerted``.

    A problem is announced once; after it was fine in between (removed from
    ``alerted``) it can be announced again.
    """
    issues = problems(directory, now)
    keys = {key for key, _ in issues}
    notices = []
    for key, reason in issues:
        tag = f"admin:backup:{key}"
        if tag not in alerted:
            alerted.add(tag)
            notices.append({
                "title": "Database backup check",
                "body": f"The newest backup archive {reason}.",
                "priority": 4,
                "tag": tag,
            })
    for tag in sorted(alerted):
        if tag.removeprefix("admin:backup:") not in keys:
            alerted.discard(tag)
            notices.append({
                "title": "Database backup check",
                "body": "The newest backup archive looks fine again.",
                "priority": 2,
                "tag": tag,
            })
    return notices


def tick(alerted: set[str], directory: str | None = None, now: float | None = None) -> int:
    """One check; returns notices sent. A notice telemetry did not accept is
    not recorded as told, so the next check tries again."""
    directory = directory or archive_dir()
    now = time.time() if now is None else now
    sent = 0
    for notice in transitions(alerted, directory, now):
        if notify_admins(notice):
            sent += 1
        else:
            alerted.discard(notice["tag"])
    return sent


def watch_loop() -> None:
    """The background thread: first check 5 minutes after start, then daily."""
    alerted: set[str] = set()
    directory = archive_dir()
    time.sleep(FIRST_CHECK_SECONDS)
    while True:
        try:
            tick(alerted, directory)
        except Exception as e:  # never let the thread die
            log.error(f"[backup-watch] unexpected error: {e}")
        time.sleep(CHECK_SECONDS)
