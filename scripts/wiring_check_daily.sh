#!/usr/bin/env bash
# wiring_check_daily.sh
# Usage: scripts/wiring_check_daily.sh            run the check, tell admins about problems
#        scripts/wiring_check_daily.sh --install  schedule it daily in this user's crontab
#
# Runs scripts/check_stack_wiring.py on the server once a day, so an address
# left stale outside a deploy (a network rebuilt by hand, a setting edited in
# the admin page) is reported within a day instead of when someone notices
# that texts or Home Assistant stopped. Any [FAIL] or [WARN] goes to every
# admin's phone through scripts/notify_admins.sh, tagged admin:wiring so each
# day's notice replaces the last. Output is appended to data/wiring_check.log.
#
# deploy_remote.sh runs --install after each deploy; it replaces any earlier
# line for this script, so it never schedules the check twice.

set -uo pipefail
export PATH="${PATH:-}:/usr/local/bin:/usr/bin:/bin"
cd "$(dirname "$0")/.." || exit 1
ROOT=$(pwd)

if [ "${1:-}" = "--install" ]; then
    line="17 7 * * * $ROOT/scripts/wiring_check_daily.sh >> $ROOT/data/wiring_check.log 2>&1"
    { crontab -l 2>/dev/null | grep -vF "scripts/wiring_check_daily.sh"; echo "$line"; } | crontab - || exit 1
    echo "[OK] wiring: daily check scheduled (07:17 server time)"
    exit 0
fi

echo "=== $(date -Is)"
out=$(python3 scripts/check_stack_wiring.py 2>&1)
rc=$?
printf '%s\n' "$out"

problems=$(printf '%s\n' "$out" | grep -E '^\[(FAIL|WARN)\] wiring:' | sed -E 's/^\[(FAIL|WARN)\] wiring: *//')
if [ "$rc" -eq 0 ] && [ -z "$problems" ]; then
    exit 0
fi
# A crash prints no wiring lines: report its last line instead.
[ -n "$problems" ] || problems=$(printf '%s\n' "$out" | tail -1)
count=$(printf '%s\n' "$problems" | wc -l | tr -d ' ')
body=$(printf '%s\n' "$problems" | head -3 | paste -sd ';' -)
[ "$count" -gt 3 ] && body="$body; and $((count - 3)) more (data/wiring_check.log)"
if [ "$rc" -ne 0 ]; then
    title="Service wiring broken"
    priority=4
else
    title="Service wiring warnings"
    priority=3
fi
scripts/notify_admins.sh "$title" "$body" "$priority" admin:wiring /admin/services
