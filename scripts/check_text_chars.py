#!/usr/bin/env python3
"""Check tracked code files for banned AI-ism and invisible characters."""

from __future__ import annotations

import subprocess
import sys
import unicodedata
from pathlib import Path

EXTENSIONS = frozenset(
    {
        "py",
        "ts",
        "tsx",
        "js",
        "jsx",
        "mjs",
        "java",
        "kt",
        "css",
        "html",
        "yml",
        "yaml",
        "sh",
        "xml",
        "toml",
        "ini",
        "txt",
        "sql",
    }
)

# Explicit allowlist for vendored/third-party files if any are tracked.
# Justify each entry with a comment.
ALLOWED_PATHS: frozenset[str] = frozenset(
    {
        # STEPBible TAGNT/TAHOT third-party linguistic datasets (use guillemets in tag syntax)
        "services/bible/tests/data/tagnt_john_3_16-17.txt",
        "services/bible/tests/data/tahot_gen_1_1-2.txt",
        # Captured Google Play Store HTML snapshots used as external scraper test fixtures
        "services/common/tests/fixtures/play/com.kiloo.subwaysurf.html",
        "services/common/tests/fixtures/play/com.roblox.client.html",
        "services/common/tests/fixtures/play/org.khanacademy.android.html",
    }
)

BANNED_CODEPOINTS: frozenset[int] = frozenset(
    {
        # Dashes (ONLY en dash and em dash)
        0x2013,
        0x2014,
        # Curly quotes and angle quotes
        0x2018,
        0x2019,
        0x201A,
        0x201B,
        0x201C,
        0x201D,
        0x201E,
        0x201F,
        0x00AB,
        0x00BB,
        0x2039,
        0x203A,
        # Ellipsis
        0x2026,
        # Arrows (U+2190-U+21FF plus extra dingbat/supplemental arrows)
        *range(0x2190, 0x2200),
        0x27F5,
        0x27F6,
        0x27F9,
        0x2794,
        0x279C,
        0x27A1,
        # Bullets and middle dots
        0x2022,
        0x2023,
        0x2043,
        0x00B7,
        0x2219,
        0x22C5,
        0x25CF,
        0x25E6,
        # Section sign and pilcrow
        0x00A7,
        0x00B6,
        # Invisible and trick characters (U+200D ZWJ handled contextually)
        0x00A0,
        0x00AD,
        0x034F,
        0x180E,
        0x200B,
        0x200C,
        0x200E,
        0x200F,
        *range(0x2028, 0x2030),
        *range(0x205F, 0x2070),
        0xFEFF,
    }
)

_EMOJI_EXTRA = frozenset(
    {
        0x00A9,
        0x00AE,
        0x203C,
        0x2049,
        0x2122,
        0x2139,
        0x24C2,
        0x25AA,
        0x25AB,
        0x25B6,
        0x25C0,
        0x25FB,
        0x25FC,
        0x25FD,
        0x25FE,
        0x2934,
        0x2935,
        0x3030,
        0x303D,
        0x3297,
        0x3299,
    }
)


def _is_emoji_base(ch: str) -> bool:
    cp = ord(ch)
    return (
        (0x1F000 <= cp <= 0x1FAFF)
        or (0x2600 <= cp <= 0x27BF)
        or (0x2300 <= cp <= 0x23FF)
        or (0x2B00 <= cp <= 0x2BFF)
        or cp in _EMOJI_EXTRA
    )


def _is_zwj_in_emoji_sequence(line: str, idx: int) -> bool:
    if idx <= 0 or idx >= len(line) - 1:
        return False

    # Walk backwards past variation selector (FE0F) or Fitzpatrick skin-tone modifiers.
    j = idx - 1
    while j >= 0 and (ord(line[j]) == 0xFE0F or 0x1F3FB <= ord(line[j]) <= 0x1F3FF):
        j -= 1
    if j < 0 or not _is_emoji_base(line[j]):
        return False

    return _is_emoji_base(line[idx + 1])


def check_text(text: str, rel_path: str) -> list[str]:
    """Return formatted violations for each banned character in text."""
    violations: list[str] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for col_no, ch in enumerate(line, start=1):
            cp = ord(ch)
            if cp == 0x200D:
                if _is_zwj_in_emoji_sequence(line, col_no - 1):
                    continue
                name = unicodedata.name(ch, "UNKNOWN")
                violations.append(f"{rel_path}:{line_no}:{col_no} U+{cp:04X} {name}")
            elif cp in BANNED_CODEPOINTS:
                name = unicodedata.name(ch, "UNKNOWN")
                violations.append(f"{rel_path}:{line_no}:{col_no} U+{cp:04X} {name}")
    return violations


def _git_tracked_files(repo_root: Path) -> list[str]:
    proc = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=repo_root,
        capture_output=True,
        check=True,
    )
    raw_paths = proc.stdout.decode("utf-8", errors="surrogateescape").split("\0")
    result: list[str] = []
    for p in raw_paths:
        if not p or p in ALLOWED_PATHS:
            continue
        ext = Path(p).suffix.lstrip(".").lower()
        if ext in EXTENSIONS:
            result.append(p)
    return result


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parents[1]
    paths = argv if argv else _git_tracked_files(repo_root)
    all_violations: list[str] = []

    for rel_path in paths:
        full_path = repo_root / rel_path
        if not full_path.is_file():
            continue
        try:
            content = full_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        all_violations.extend(check_text(content, rel_path))

    if all_violations:
        sys.stderr.write(
            f"Found {len(all_violations)} banned character(s) in tracked files:\n"
        )
        for item in all_violations:
            sys.stderr.write(f"{item}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
