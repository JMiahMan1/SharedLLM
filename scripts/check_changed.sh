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
  ruff check -- "$@"
  exit 0
fi

echo "Usage: $0 {eslint|tsc|ruff} [files...]" >&2
exit 2
