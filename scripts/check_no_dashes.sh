#!/usr/bin/env bash
set -euo pipefail

dashes="$(printf '\xe2\x80\x94\xe2\x80\x93')"
matches="$(
  git ls-files \
    | grep -E '\.(py|ts|tsx|js|jsx|mjs|java|kt|css|html|ya?ml|sh|xml|toml|ini|txt|sql)$' \
    | xargs grep -n "[$dashes]" || true
)"

if [ -n "$matches" ]; then
  printf '%s\n' "$matches" >&2
  exit 1
fi
