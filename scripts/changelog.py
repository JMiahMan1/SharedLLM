"""What each deploy changed, for the app's What's new page.

deploy_remote.sh runs this on the server at the end of every deploy, finished or
not. It works out which merged changes went live from git itself, so nobody has to
write a changelog: a change counts for a service from the deploy that restarted
that service with it, not from the day it was merged.

    python3 scripts/changelog.py --services "gateway ui" [--outcome ok|failed|stopped] [--reason TEXT]

It prints ``Changelog: deploy-<id>``, which the deploy's notice links to. The file
is data/app_updates/changelog.json; the gateway serves it at /api/changelog.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

FILE = Path("data/app_updates/changelog.json")
KEEP = 300
#: On a server without a changelog, this much history fills it.
BACKFILL_DAYS = 45
MAX_DETAILS = 12
MAX_TEXT = 1200

_MERGE = re.compile(r"^Merge pull request #(\d+) from ")
_TRAILER = re.compile(r"^(co-authored-by|signed-off-by|claude-session|generated with)\b", re.IGNORECASE)
_KIND = re.compile(r"^(feat|fix|chore|refactor|perf|style|build|revert)(\([^)]*\))?!?:\s*", re.IGNORECASE)
_CODE = re.compile(r"\.(py|ts|tsx|js|css|html|kt|java|json|ya?ml|sh|conf|txt|xml)$")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def known(sha: str) -> bool:
    return bool(sha) and subprocess.run(
        ["git", "merge-base", "--is-ancestor", sha, "HEAD"], capture_output=True,
    ).returncode == 0


def touched(paths: list[str]) -> set[str]:
    """The services a change is part of; "*" when every service carries it."""
    out: set[str] = set()
    for path in paths:
        parts = path.split("/")
        if parts[0] != "services" or {"tests", "e2e"} & set(parts) or not _CODE.search(path) or re.search(r"\.(test|spec)\.", path):
            continue
        out.add("*" if len(parts) < 3 or parts[1] == "common" else parts[1])
    return out


def _paragraphs(message: str) -> list[str]:
    lines = [line for line in message.strip().splitlines() if not _TRAILER.match(line.strip())]
    blocks = re.split(r"\n\s*\n", "\n".join(lines))
    return [_plain(" ".join(block.split()))[:MAX_TEXT] for block in blocks if block.strip()]


def _plain(text: str) -> str:
    """Without the "fix(ui):" some commits start with, which says nothing to a reader."""
    text = _KIND.sub("", text.strip())
    return text[:1].upper() + text[1:]


def _records(*args: str) -> list[list[str]]:
    """git log's commits, each as its fields (\x1e starts a commit, \x1f ends a field)."""
    return [record.split("\x1f") for record in git("log", *args).split("\x1e")[1:]]


def _branch_messages(mainline: list[str], *range_args: str) -> dict[str, list[str]]:
    """The commit messages each merge brought in, oldest first. ``mainline`` is newest first."""
    commits = {sha: (parents.split(), body) for sha, parents, body in _records("--format=%x1e%H%x1f%P%x1f%B", *range_args)}
    seen = set(mainline)
    brought: dict[str, list[str]] = {}
    for merge in reversed(mainline):
        found: list[str] = []
        todo = commits[merge][0][1:]
        while todo:
            sha = todo.pop()
            if sha in seen or sha not in commits:
                continue
            seen.add(sha)
            parents, body = commits[sha]
            todo += parents
            if len(parents) < 2:
                found.append(body)
        brought[merge] = found[::-1]
    return brought


def merged(*range_args: str) -> list[dict]:
    """The changes in a range that are part of a running service, newest first.

    Two git calls whatever the range, so a long history costs a deploy nothing.
    """
    main = _records("--first-parent", "--diff-merges=first-parent", "--name-only",
                    "--format=%x1e%H%x1f%cI%x1f%s%x1f%b%x1f", *range_args)
    branches = _branch_messages([fields[0] for fields in main], *range_args) if main else {}
    out: list[dict] = []
    for sha, at, subject, body, files in main:
        services = touched(files.split("\n"))
        if not services:
            continue
        pull = _MERGE.match(subject)
        texts = _paragraphs(body)
        title = texts.pop(0) if pull and texts else _plain(subject)
        texts += [text for message in branches[sha] for text in _paragraphs(message)]
        details = [text for text in dict.fromkeys(texts) if text != title]
        out.append({
            "sha": sha[:9],
            "pr": int(pull.group(1)) if pull else None,
            "title": title[:300],
            "details": details[:MAX_DETAILS],
            "services": sorted(services),
            "at": at,
        })
    return out


def backfill() -> list[dict]:
    """The recent past of a server that never kept a changelog: one entry a day."""
    days: dict[str, dict] = {}
    for item in merged(f"--since={BACKFILL_DAYS} days ago", "HEAD"):
        day = item["at"][:10]
        entry = days.setdefault(day, {
            "id": f"deploy-day-{day}", "at": item["at"], "sha": item["sha"], "outcome": "ok",
            "services": [], "changes": [], "reason": "",
        })
        entry["changes"].append(item)
        entry["services"] = sorted({*entry["services"], *item["services"]} - {"*"})
    return list(days.values())


def record(data: dict, services: list[str], outcome: str, reason: str, now: datetime) -> dict:
    """Add this deploy to ``data`` and return its entry."""
    head = git("rev-parse", "HEAD").strip()
    live: dict[str, str] = data.setdefault("services", {})
    deploys: list[dict] = data.setdefault("deploys", [])
    changes: dict[str, dict] = {}
    if outcome == "ok":
        if not deploys:
            deploys += backfill()
        shown = {item["sha"] for entry in deploys for item in entry["changes"]}
        ranges: dict[str, list[dict]] = {}
        for service in services:
            # A service seen for the first time has no last deploy to compare
            # with: its past is what the backfill showed.
            base = live.get(service, "")
            if known(base):
                if base not in ranges:
                    ranges[base] = merged(f"{base}..{head}")
                for item in ranges[base]:
                    if not {service, "*"}.isdisjoint(item["services"]) and item["sha"] not in shown:
                        changes[item["sha"]] = item
            live[service] = head
    entry = {
        "id": f"deploy-{head[:9]}-{int(now.timestamp())}",
        "at": now.isoformat(timespec="seconds"),
        "sha": head[:9],
        "outcome": outcome,
        "services": sorted(services),
        "changes": sorted(changes.values(), key=lambda item: item["at"], reverse=True),
        "reason": reason[:MAX_TEXT],
    }
    deploys.insert(0, entry)
    deploys.sort(key=lambda item: datetime.fromisoformat(item["at"]), reverse=True)
    del deploys[KEEP:]
    return entry


def load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    return data if isinstance(data, dict) else {}


def save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as out:
        json.dump(data, out, ensure_ascii=False, indent=1)
    os.chmod(out.name, 0o644)
    os.replace(out.name, path)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--services", required=True)
    parser.add_argument("--outcome", choices=("ok", "failed", "stopped"), default="ok")
    parser.add_argument("--reason", default="")
    parser.add_argument("--file", type=Path, default=FILE)
    args = parser.parse_args(argv)
    data = load(args.file)
    entry = record(data, args.services.split(), args.outcome, args.reason, datetime.now(UTC))
    save(args.file, data)
    print(f"Changelog: {entry['id']}")


if __name__ == "__main__":
    main()
