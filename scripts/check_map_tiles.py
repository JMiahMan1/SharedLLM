#!/usr/bin/env python3
"""Check that the phones can load the map, the way the Android app does.

The app serves its pages from https://localhost and asks the Jarvis server for
map tiles and label fonts, so every request is cross-origin. A browser drops
the answer unless it carries exactly one Access-Control-Allow-Origin header
that allows that origin; two headers (Caddy's "*" plus the tile server's own)
made every phone's map black on 2026-12-11 while desktop browsers, which load
the page from the server itself, looked fine.

Run on the server (deploy_remote.sh does, after each deploy):

    python3 scripts/check_map_tiles.py                     # local Caddy
    python3 scripts/check_map_tiles.py --base https://jarvis.example.com

Prints [OK] or [FAIL] lines; exits 1 on any FAIL. Standard library only.
"""
from __future__ import annotations

import argparse
import sys
import urllib.error
import urllib.request

APP_ORIGIN = "https://localhost"
#: A tile over Phoenix (z10) and the first glyph range of each label font.
PROBES = (
    ("tile", "/map-tiles/north-america-latest/10/196/411"),
    ("label font", "/map-tiles/font/Open%20Sans%20Regular/0-255"),
    ("bold label font", "/map-tiles/font/Open%20Sans%20SemiBold/0-255"),
)


def cors_problem(allow_origins: list[str], origin: str = APP_ORIGIN) -> str | None:
    """Why a browser at ``origin`` would refuse this answer, or None when it accepts it."""
    values = [v.strip() for header in allow_origins for v in header.split(",") if v.strip()]
    if not values:
        return "no Access-Control-Allow-Origin header"
    if len(values) > 1:
        return f"{len(values)} Access-Control-Allow-Origin values ({', '.join(values)}); browsers accept exactly one"
    if values[0] not in ("*", origin):
        return f"Access-Control-Allow-Origin is {values[0]}, not {origin} or *"
    return None


def check(base: str, path: str, timeout: float = 10.0) -> str | None:
    """None when the app could load ``path`` from ``base``; otherwise the reason."""
    req = urllib.request.Request(base.rstrip("/") + path, headers={"Origin": APP_ORIGIN, "Accept-Encoding": "gzip"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            headers = resp.headers
            status = resp.status
    except urllib.error.HTTPError as exc:
        return f"HTTP {exc.code}"
    except (urllib.error.URLError, OSError) as exc:
        return f"not reachable: {exc}"
    if status != 200:
        return f"HTTP {status}"
    if not body:
        return "empty answer"
    if "protobuf" not in (headers.get("Content-Type") or ""):
        return f"content type {headers.get('Content-Type')!r}, not protobuf"
    return cors_problem(headers.get_all("Access-Control-Allow-Origin") or [])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", action="append",
                        help="server origin to check (repeatable); default the local Caddy at http://127.0.0.1:8080")
    args = parser.parse_args(argv)
    failed = False
    for base in args.base or ["http://127.0.0.1:8080"]:
        for name, path in PROBES:
            problem = check(base, path)
            if problem:
                failed = True
                print(f"[FAIL] map tiles: the app cannot load the {name} from {base}: {problem}")
        if not failed:
            print(f"[OK] map tiles: tiles and label fonts load cross-origin from {base}, as the phone app asks")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
