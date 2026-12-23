#!/usr/bin/env python3
"""Read the logs of every running service and list the faults, grouped.

A page that opens does not prove that the services behind it work: refused
notices and a delete that always failed were only visible in the logs. Runs on
the host after every deploy (scripts/deploy_remote.sh) and by hand:

    python3 scripts/check_service_logs.py --since 6h
    python3 scripts/check_service_logs.py --since 10m --settle 60

Prints one "[WARN] logs: ..." line for each kind of fault, most frequent first,
and exits 0; ``--strict`` exits 1 when there is an error (not a warning).
Numbers, ids and query strings are removed, so equal faults count together and
no key or address is printed.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import json
import re
import subprocess
import sys
import time

PREFIX = "sharedllm_"
ERROR = re.compile(r"\b(ERROR|CRITICAL|FATAL)\b|^Traceback|^\w*(Error|Exception):|\" 5\d\d\b")
#: A service refusing another service's request: the sender believes it worked.
REFUSED = re.compile(r"\"POST /(api/telemetry/notify|internal/)\S* HTTP/[\d.]+\" 4\d\d")
WARNING = re.compile(r"\bWARN(ING)?\b")
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_SECRETISH = re.compile(r"(?i)\b(authorization|api[_-]?key|token|password|secret|cookie)\b(['\"]?\s*[:=]\s*)\S+")


def normal(line: str) -> str:
    """The line without what differs between two equal faults, or is private."""
    line = _ANSI.sub("", line).strip()
    if line.startswith("{"):
        try:
            doc = json.loads(line)
            line = f"{doc.get('level', '')} {doc.get('logger', '')} {doc.get('message', '')}"
        except (ValueError, AttributeError):
            pass
    line = re.sub(r"\?[^\s\"]*", "", line)
    line = _SECRETISH.sub(r"\1\2***", line)
    line = re.sub(r"\d{4}-\d\d-\d\d[T ][\d:.,]+Z?(\+\d\d:?\d\d)?", "", line)
    line = re.sub(r"\b(?=\w*\d)[0-9a-fA-F-]{8,}\b", "#", line)
    # Status codes say what went wrong; every other number only splits groups.
    line = re.sub(r"(?<![\d.])(?<!HTTP )(?<!\" )\d+(\.\d+)*", "N", line)
    return re.sub(r"\s+", " ", line).strip()[:200]


def level(line: str) -> str | None:
    line = _ANSI.sub("", line)
    if line.startswith("{"):
        try:
            name = str(json.loads(line).get("level") or "").upper()
        except (ValueError, AttributeError):
            name = ""
        if name in ("ERROR", "CRITICAL", "FATAL"):
            return "error"
        if name.startswith("WARN"):
            return "warning"
        # An access line in JSON has level INFO; its status still counts.
        return "error" if re.search(r"\" 5\d\d\b|\\\" 5\d\d\b", line) else None
    if ERROR.search(line) or REFUSED.search(line):
        return "error"
    return "warning" if WARNING.search(line) else None


def group(text: str) -> collections.Counter[tuple[str, str]]:
    found: collections.Counter[tuple[str, str]] = collections.Counter()
    for line in text.splitlines():
        kind = level(line)
        if kind:
            found[(kind, normal(line))] += 1
    return found


def containers() -> list[str]:
    out = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True, check=True).stdout
    return sorted(name for name in out.split() if name.startswith(PREFIX))


def read(name: str, since: str) -> str:
    done = subprocess.run(["docker", "logs", "--since", since, name], capture_output=True, text=True,
                          errors="replace", timeout=90, check=False)
    return done.stdout + "\n" + done.stderr


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--since", default="1h", help="how far back, as docker logs takes it (default 1h)")
    parser.add_argument("--settle", type=int, default=0, help="wait this many seconds first")
    parser.add_argument("--top", type=int, default=5, help="kinds of fault shown for each service")
    parser.add_argument("--strict", action="store_true", help="exit 1 when a service logged an error")
    args = parser.parse_args(argv)
    if args.settle:
        time.sleep(args.settle)
    names = containers()
    errors = 0
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for name, future in [(n, pool.submit(read, n, args.since)) for n in names]:
            service = name.removeprefix(PREFIX)
            try:
                found = group(future.result())
            except subprocess.TimeoutExpired:
                print(f"[WARN] logs: {service}: its log could not be read in time")
                continue
            errors += sum(n for (kind, _), n in found.items() if kind == "error")
            ranked = sorted(found.items(), key=lambda item: (item[0][0] != "error", -item[1]))
            for (kind, line), count in ranked[: args.top]:
                print(f"[WARN] logs: {service}: {count}x {kind}: {line}")
    if not errors:
        print(f"[OK] logs: no errors in {len(names)} services in the last {args.since}")
    return 1 if errors and args.strict else 0


if __name__ == "__main__":
    sys.exit(main())
