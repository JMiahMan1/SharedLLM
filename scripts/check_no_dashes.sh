#!/usr/bin/env bash
# Fail if any tracked code file contains an em dash (U+2014) or en dash (U+2013).
set -euo pipefail

em="$(printf '\xe2\x80\x94')"
en="$(printf '\xe2\x80\x93')"
matches="$(
  git ls-files -z \
    | grep -zE '\.(py|ts|tsx|js|jsx|mjs|java|kt|css|html|ya?ml|sh|xml|toml|ini|txt|sql)$' \
    | xargs -0 grep -nF -e "$em" -e "$en" || true
)"

if [ -n "$matches" ]; then
  printf 'Em/en dashes are not allowed in code:\n%s\n' "$matches" >&2
  exit 1
fi
