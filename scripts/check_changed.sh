#!/usr/bin/env bash
set -euo pipefail

mode="${1:-}"
shift || true

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd "$script_dir/.." && pwd)"
caller_cwd="$(pwd)"

ensure_ui_deps() {
  if [ ! -d "$repo_root/services/ui/node_modules" ]; then
    (cd "$repo_root/services/ui" && npm ci)
  fi
}

if [ "$mode" = "eslint" ]; then
  ensure_ui_deps
  if [ "$#" -eq 0 ]; then
    echo "check_changed.sh eslint: no files provided" >&2
    exit 1
  fi
  files=()
  for f in "$@"; do
    if [[ "$f" = /* ]]; then
      abs="$f"
    else
      abs="$caller_cwd/$f"
    fi
    if [[ "$abs" == "$repo_root"/services/ui/* ]]; then
      files+=("${abs#"$repo_root"/services/ui/}")
    elif [[ "$f" == services/ui/* ]]; then
      files+=("${f#services/ui/}")
    else
      files+=("$f")
    fi
  done
  cd "$repo_root/services/ui"
  npx --no-install eslint --quiet --no-error-on-unmatched-pattern -- "${files[@]}"
  exit 0
fi

if [ "$mode" = "tsc" ]; then
  ensure_ui_deps
  cd "$repo_root/services/ui"
  npx --no-install tsc -b
  exit 0
fi

if [ "$mode" = "ruff" ]; then
  if [ "$#" -eq 0 ]; then
    echo "check_changed.sh ruff: no files provided" >&2
    exit 1
  fi
  cd "$caller_cwd"
  base="$(git merge-base HEAD origin/microservices 2>/dev/null)" || {
    echo "check_changed.sh ruff: cannot determine merge base with origin/microservices" >&2
    exit 1
  }
  python3 - "$base" "$@" <<'PY'
import json
import subprocess
import sys
from collections import Counter

base = sys.argv[1]
files = sys.argv[2:]
failed = False


def run_cmd(cmd, *, stdin=None):
    try:
        return subprocess.run(cmd, input=stdin, capture_output=True, text=True)
    except FileNotFoundError:
        sys.stderr.write(f"check_changed.sh ruff: tool not found: {cmd[0]}\n")
        sys.exit(2)


def ruff_json(cmd, *, stdin=None):
    proc = run_cmd(cmd, stdin=stdin)
    if proc.returncode not in (0, 1):
        if proc.stderr:
            sys.stderr.write(proc.stderr)
        if proc.stdout:
            sys.stderr.write(proc.stdout)
        sys.stderr.write(f"check_changed.sh ruff: command failed: {' '.join(cmd)}\n")
        sys.exit(2)
    out = proc.stdout.strip()
    if not out:
        return []
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        sys.stderr.write(f"check_changed.sh ruff: could not parse ruff output for: {' '.join(cmd)}\n")
        sys.exit(2)


for path in files:
    current = ruff_json(["ruff", "check", "--output-format=json", "--", path])
    exists = run_cmd(["git", "cat-file", "-e", f"{base}:{path}"])
    if exists.returncode != 0:
        if current:
            failed = True
            sys.stderr.write(f"{path}: new file must be clean (ruff findings):\n")
            for item in current:
                loc = item.get("location", {})
                line = loc.get("row", "?")
                col = loc.get("column", "?")
                code = item.get("code", "?")
                msg = item.get("message", "")
                sys.stderr.write(f"  {path}:{line}:{col} {code} {msg}\n")
        continue

    shown = run_cmd(["git", "show", f"{base}:{path}"])
    if shown.returncode != 0:
        if shown.stderr:
            sys.stderr.write(shown.stderr)
        sys.stderr.write(f"check_changed.sh ruff: cannot read base version of {path}\n")
        sys.exit(2)

    before = ruff_json(
        ["ruff", "check", "--output-format=json", "--stdin-filename", path, "-"],
        stdin=shown.stdout,
    )

    before_counts = Counter(item.get("code", "?") for item in before)
    after_counts = Counter(item.get("code", "?") for item in current)
    added_codes = []
    for code, after_n in after_counts.items():
        if after_n > before_counts.get(code, 0):
            added_codes.append(code)

    if added_codes:
        failed = True
        sys.stderr.write(f"{path}: ruff errors added by this change:\n")
        for item in current:
            code = item.get("code", "?")
            if code in set(added_codes):
                loc = item.get("location", {})
                line = loc.get("row", "?")
                col = loc.get("column", "?")
                msg = item.get("message", "")
                sys.stderr.write(f"  {path}:{line}:{col} {code} {msg}\n")

if failed:
    sys.exit(1)
PY
  exit 0
fi

echo "Usage: $0 {eslint|tsc|ruff} [files...]" >&2
exit 2
