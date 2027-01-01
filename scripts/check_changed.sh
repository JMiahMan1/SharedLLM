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

if [ "$mode" = "browser" ]; then
  # Runs the browser tests that a change adds or edits, on a phone, a computer and an upright
  # tablet. A test file in which nothing ran (all skipped) has proven nothing, so it fails too.
  files=()
  for f in "$@"; do
    if [ -f "$repo_root/services/ui/${f#services/ui/}" ]; then files+=("${f#services/ui/}"); fi
  done
  if [ "${#files[@]}" -eq 0 ]; then
    echo "check_changed.sh browser: only removed test files, nothing to run"
    exit 0
  fi
  ensure_ui_deps
  cd "$repo_root/services/ui"
  projects=(--project=hermetic-mobile --project=hermetic-desktop --project=hermetic-tablet-portrait)
  failed=0
  log="$(mktemp)"
  trap 'rm -f "$log"' EXIT
  for file in "${files[@]}"; do
    # The file name is a pattern to Playwright: anchor it, so a.spec.ts does not also run ba.spec.ts.
    pattern="/${file//./\\.}\$"
    if ! listed="$(npx --no-install playwright test "$pattern" "${projects[@]}" --list --pass-with-no-tests 2>&1)"; then
      echo "$listed"; echo "$file: the test file does not load"; failed=1; continue
    fi
    if grep -q "^Total: 0 tests" <<<"$listed"; then
      echo "$file: not a test for these screen sizes, left to the full run"; continue
    fi
    status=0
    npx --no-install playwright test "$pattern" "${projects[@]}" --workers=2 --retries=1 --reporter=list 2>&1 | tee "$log" || status=$?
    if [ "$status" -ne 0 ]; then
      echo "$file: browser tests failed"; failed=1
    elif ! grep -qE "^ *[0-9]+ (passed|flaky)" "$log"; then
      echo "$file: every test was skipped, so nothing was checked"; failed=1
    fi
  done
  exit "$failed"
fi

if [ "$mode" = "json" ]; then
  if [ "$#" -eq 0 ]; then
    echo "check_changed.sh json: no files provided" >&2
    exit 1
  fi
  cd "$caller_cwd"
  failed=0
  for f in "$@"; do
    [ -f "$f" ] || continue
    if ! python3 - "$f" <<'PY'
import json
import sys

path = sys.argv[1]
try:
    with open(path, "r", encoding="utf-8") as fh:
        json.load(fh)
except Exception as exc:
    sys.stderr.write(f"{path}: invalid JSON: {exc}\n")
    sys.exit(1)
PY
    then
      failed=1
    fi
  done
  exit "$failed"
fi

if [ "$mode" = "toml" ]; then
  if [ "$#" -eq 0 ]; then
    echo "check_changed.sh toml: no files provided" >&2
    exit 1
  fi
  cd "$caller_cwd"
  failed=0
  for f in "$@"; do
    [ -f "$f" ] || continue
    if ! python3 - "$f" <<'PY'
import sys
import tomllib

path = sys.argv[1]
try:
    with open(path, "rb") as fh:
        tomllib.load(fh)
except Exception as exc:
    sys.stderr.write(f"{path}: invalid TOML: {exc}\n")
    sys.exit(1)
PY
    then
      failed=1
    fi
  done
  exit "$failed"
fi

if [ "$mode" = "sh-syntax" ]; then
  if [ "$#" -eq 0 ]; then
    echo "check_changed.sh sh-syntax: no files provided" >&2
    exit 1
  fi
  cd "$caller_cwd"
  failed=0
  for f in "$@"; do
    [ -f "$f" ] || continue
    if ! err=$(bash -n "$f" 2>&1); then
      if [ -n "$err" ]; then
        printf '%s\n' "$err" | sed "s|^|$f: |" >&2
      else
        echo "$f: shell syntax check failed" >&2
      fi
      failed=1
    fi
  done
  exit "$failed"
fi

echo "Usage: $0 {eslint|tsc|ruff|browser|json|toml|sh-syntax} [files...]" >&2
exit 2
