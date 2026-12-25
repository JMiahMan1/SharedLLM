#!/bin/bash
# deploy_remote.sh
# Usage: ./deploy_remote.sh [user@machine_ip] [path_to_app]

set -euo pipefail

# The whole script is one brace group, closed by "}" and "exit" on the last
# lines. Bash reads a script incrementally, so a file edited while a deploy is
# running used to be executed half old, half new: a deploy hit "syntax error
# near unexpected token" and still printed "[OK] Deployment Verification
# Successful". A group is parsed in full before any of it runs, and the
# trailing exit stops bash from reading anything appended later.
{
# Any failing command stops the deploy and says where. (set -e alone exits
# silently, which reads like a hang or, worse, like the last [OK] line.)
trap 'echo "[FAIL] deploy_remote.sh line $LINENO: command failed (exit $?): $BASH_COMMAND" >&2' ERR

# --dry-run: run the changed-files checks (and the Caddy comparison the end of
# a deploy would make) and show what a deploy would do, without changing
# anything: no config sync, no .env merge, no build wait, no containers.
DRY_RUN=false
if [ "${1:-}" = "--dry-run" ]; then
    DRY_RUN=true
    shift
fi

ARG_HOST=$1
if [ -z "$ARG_HOST" ]; then
    echo "ERROR: No host argument provided."
    echo "Usage: ./deploy_remote.sh [--dry-run] [user@machine_ip] [path_to_app]"
    exit 1
fi
HOST="$ARG_HOST"
# Unset: DEPLOY_DIR, else "SharedLLM", which ssh resolves in the remote
# user's home directory.
DIR="${2:-${DEPLOY_DIR:-SharedLLM}}"

# Which services this deploy is for. Accepts them as extra args; otherwise
# derives them from the last two commits.
#
# This matters for more than tidiness: `docker compose up --force-recreate`
# with no service names recreates every container in the project, including
# unrelated wsbox-* ones, so each deploy briefly takes the whole stack down.
shift $(( $# > 2 ? 2 : $# ))
if [ $# -ge 1 ]; then
    SERVICES="$@"
else
    SERVICES=$(git diff --name-only HEAD~2..HEAD -- 'services/*/*.py' 2>/dev/null \
        | sed -n 's|^services/\([^/]*\)/.*|\1|p' | sort -u | tr '\n' ' ')
fi
if [ -z "$SERVICES" ]; then
    # Never fall back to "recreate everything" -- that is the behaviour this
    # variable exists to prevent.
    echo "[FAIL] Could not determine which services to deploy. Pass them explicitly:"
    echo "       $0 <host> <path> <service> [service...]"
    exit 1
fi

echo "[OK] Services to deploy on ${HOST}: $SERVICES"
if [ "$DRY_RUN" = true ]; then
    echo "[OK] Dry run: no changes will be made on ${HOST}."
fi

# Function to wait ONLY for the image build (Build & Push Images) to finish.
# It does NOT wait for E2E/test pipelines; those run independently and do not
# block deployment.
wait_for_build() {
    local branch="$1"
    local expect_sha="$2"
    local accept_shas
    accept_shas=$( { echo "$expect_sha"; git rev-list "${expect_sha}..HEAD" 2>/dev/null; } | jq -R . | jq -sc .)
    echo "Waiting for 'Build & Push Images' ($expect_sha) on $branch to finish..."
    local max_attempts=90
    local attempt=0
    local wait_time=10

    while [ $attempt -lt $max_attempts ]; do
        # One call for all three fields. Asking for status, conclusion and
        # headSha separately meant reading them from three different moments:
        # GitHub flips status to "completed" before it populates conclusion, so
        # the script could pair a completed status with an empty conclusion and
        # declare the build failed while it was still being finalised.
        # Query the workflow itself: filtering the newest N branch runs missed
        # this workflow entirely on commits that also trigger docs/UI/APK/E2E.
        # GitHub applies the paths filter to the whole push, so a code commit
        # pushed with docs commits on top is built under the newest SHA of that
        # push. Any commit from expect_sha up to HEAD therefore counts: the ones
        # after expect_sha touch nothing the images are built from.
        # GitHub's --branch filter can omit the finished run for the newest
        # merge commit for a long time, so query without --branch and select, in
        # jq, runs whose headSha is in the accepted range AND whose headBranch
        # is the branch being deployed (event push).
        local run
        local gh_err_file
        gh_err_file=$(mktemp "${TMPDIR:-/tmp}/deploy_remote.gh.XXXXXX")
        run=$(gh run list --workflow=build-images.yml --limit 30 \
            --json headSha,headBranch,status,conclusion,event 2>"$gh_err_file" \
            | jq -c --arg branch "$branch" --argjson shas "$accept_shas" \
                '[.[] | select(.headSha as $h | $shas | index($h))
                  | select(.headBranch == $branch and .event == "push")][0] // {}') || true
        if [ -z "$run" ]; then
            run="{}"
        fi
        if [ -s "$gh_err_file" ]; then
            echo "[WARN] gh run list: $(cat "$gh_err_file")" >&2
        fi
        rm -f "$gh_err_file"

        local run_status run_conclusion
        run_status=$(printf '%s' "$run" | jq -r '.status // ""')
        run_conclusion=$(printf '%s' "$run" | jq -r '.conclusion // ""')

        if [ "$run_status" = "completed" ] && [ "$run_conclusion" = "success" ]; then
            # The commit the images carry as org.opencontainers.image.revision.
            BUILT_SHA=$(printf '%s' "$run" | jq -r '.headSha // ""')
            echo "[OK] Build & Push Images (${expect_sha:0:8}) completed successfully."
            return 0
        fi

        # An empty conclusion on a completed run is the API settling, not a
        # verdict. Treating it as failure aborted deploys that were about to
        # succeed.
        if [ "$run_status" = "completed" ] && [ -n "$run_conclusion" ] && [ "$run_conclusion" != "success" ]; then
            echo "[FAIL] Build & Push Images (${expect_sha:0:8}) failed with conclusion: $run_conclusion"
            exit 1
        fi

        if [ -z "$run_status" ]; then
            echo "No 'Build & Push Images' run for ${expect_sha:0:8} on $branch yet... (${attempt}/${max_attempts})"
        else
            echo "Build & Push Images (${expect_sha:0:8}) status: ${run_status}${run_conclusion:+ ($run_conclusion)}... (${attempt}/${max_attempts})"
        fi
        sleep $wait_time
        attempt=$((attempt + 1))
    done

    echo "[FAIL] Timeout waiting for Build & Push Images (${expect_sha:0:8})."
    exit 1
}

# Check that every deployed service runs an image built from the right commit.
#
# Arguments: the commit CI built (BUILT_SHA), the remote log, then the services.
# The server prints one "REVISION <service> <revision>" line per service (or
# "upstream" for images no commit builds). A service passes when its revision
# is BUILT_SHA, or an older commit with no change to services/<service> or
# services/common since (CI only rebuilds changed services, so an unchanged
# one legitimately keeps the image of the last commit that changed it).
# Anything else, or no report at all, fails the deploy and names the service.
#: The paths an image is built from, for "did CI rebuild this service since
#: that revision" questions. Caddy is the one service whose image comes from a
#: file at the repository root rather than services/<name>, so testing it
#: against services/caddy claimed a stale image every time services/common
#: moved, and failed a deploy whose caddy image was in fact current.
built_from() {
    case "$1" in
        caddy) echo "Caddyfile" ;;
        ui) echo "services/ui" ;;
        *) echo "services/$1 services/common" ;;
    esac
}


verify_deployed_revisions() {
    local expect="$1" log="$2" service rev bad=0
    shift 2
    if [ -z "$expect" ]; then
        echo "[FAIL] No built commit recorded; cannot verify what was deployed."
        return 1
    fi
    for service in "$@"; do
        rev=$(sed -n "s/^REVISION ${service} //p" "$log" | tail -1 | tr -d '\r')
        if [ -z "$rev" ]; then
            echo "[FAIL] $service: the server reported no image revision (container missing?)"
            bad=1
        elif [ "$rev" = "upstream" ]; then
            echo "[OK] $service: upstream image, no revision to check"
        elif [ "$rev" = "none" ]; then
            echo "[FAIL] $service: running image has no org.opencontainers.image.revision label (expected ${expect:0:12})"
            bad=1
        elif [ "$rev" = "$expect" ]; then
            echo "[OK] $service is on ${expect:0:12}"
        elif git cat-file -e "${rev}^{commit}" 2>/dev/null \
            && git merge-base --is-ancestor "$rev" "$expect" 2>/dev/null \
            && [ -z "$(git log --format=%H "${rev}..${expect}" -- $(built_from "$service") 2>/dev/null)" ]; then
            echo "[OK] $service is on ${rev:0:12} (unchanged since; CI did not rebuild it)"
        else
            echo "[FAIL] $service is running revision ${rev:0:12}, expected ${expect:0:12}"
            bad=1
        fi
    done
    return "$bad"
}

# When the files a service is built from changed between the version running
# on the host and the version being deployed, but that service is not in the
# deploy list, the deploy reports OK while the live site keeps the old
# version: a new Caddy route worked nowhere until caddy was deployed too.
#
# Caddy is the one service added on its own: the running container serves the
# repository's Caddyfile directly, so its file is read out of the container,
# not from the host's checkout. Every other changed service is only warned
# about ("Changed but not deployed: ..."), at the start and again as the last
# line -- adding services nobody asked for would recreate containers the
# operator chose not to touch.
#
# The file-to-service mapping is built_from(), the same one the revision check
# uses; the service names come from the checkout's services/ directories, so
# there is no second hardcoded list. Sets CHANGED_NOT_DEPLOYED (comma-
# separated) for the caller to print again at the end.
#
# Each service is compared with the revision of the image it runs. The host's
# checkout moves on with every deploy, also a partial one, so comparing with
# that alone would name a skipped service once and never again. Documents and
# tests do not change what a service does, so they are left out.
check_changed_services() {
    local host="$1" dir="$2" running_sha running_caddyfile deploy_caddyfile svc_dir service changed revisions since
    CHANGED_NOT_DEPLOYED=""
    running_sha=$(ssh $SSH_OPTS "$host" "cd '$dir' && git rev-parse HEAD 2>/dev/null" || echo "")
    if [ -z "$running_sha" ] || ! git cat-file -e "${running_sha}^{commit}" 2>/dev/null; then
        echo "[WARN] The host's running commit is not known in this checkout; cannot check for changed-but-undeployed services."
        return 0
    fi
    echo "[..] Host runs ${running_sha:0:12}; comparing its files with the version being deployed."
    running_caddyfile=$(ssh $SSH_OPTS "$host" "docker exec sharedllm_caddy cat /etc/caddy/Caddyfile 2>/dev/null" || echo "")
    deploy_caddyfile=$(git show HEAD:Caddyfile 2>/dev/null || echo "")
    if [ -n "$running_caddyfile" ] && [ -n "$deploy_caddyfile" ] && [ "$running_caddyfile" != "$deploy_caddyfile" ]; then
        case " $SERVICES " in
            *" caddy "*) ;;
            *)
                echo "[WARN] Caddyfile changed since the running version; adding caddy to the deploy."
                SERVICES="$SERVICES caddy"
                ;;
        esac
    fi
    # services/common is shared code, not a service: the services built from
    # it are reported individually by the same built_from() mapping.
    [ -d services ] || return 0
    revisions=$(ssh $SSH_OPTS "$host" "docker ps --format '{{.Names}} {{.Label \"org.opencontainers.image.revision\"}}' 2>/dev/null" || echo "")
    for svc_dir in services/*/; do
        service=$(basename "$svc_dir")
        [ "$service" = "common" ] && continue
        case " $SERVICES " in *" $service "*) continue ;; esac
        since=$(printf '%s\n' "$revisions" | awk -v name="sharedllm_$service" '$1 == name {print $2; exit}')
        if [ -z "$since" ] || ! git cat-file -e "${since}^{commit}" 2>/dev/null; then
            since="$running_sha"
        fi
        # built_from's paths are word-split on purpose, as in the revision check.
        # shellcheck disable=SC2046
        changed=$(git diff --name-only "$since" HEAD -- $(built_from "$service") \
            ':(exclude)*.md' ':(exclude)*/tests/*' 2>/dev/null || echo "")
        if [ -n "$changed" ]; then
            CHANGED_NOT_DEPLOYED="${CHANGED_NOT_DEPLOYED:+$CHANGED_NOT_DEPLOYED, }$service"
        fi
    done
    if [ -n "$CHANGED_NOT_DEPLOYED" ]; then
        echo "[WARN] Changed but not deployed: $CHANGED_NOT_DEPLOYED"
    fi
}

# Decide which branch the host gets, in BRANCH, and refuse one GitHub does not
# have: no image build would ever come for it, and the host could not check it
# out. A local branch made for the deploy used to wait 15 minutes for a build.
# A detached HEAD (CI checkout, git worktree) resolves to the literal string
# "HEAD", which turns every remote git op into a silent no-op and leaves the
# server on a stale commit, so it falls back to the real branch.
resolve_deploy_branch() {
    BRANCH=$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo HEAD)
    if [ -n "${DEPLOY_BRANCH:-}" ]; then
        BRANCH="$DEPLOY_BRANCH"
    elif [ "$BRANCH" = "HEAD" ]; then
        BRANCH=microservices
        echo "WARN: detached HEAD; deploying branch '$BRANCH' explicitly."
    fi
    if ! git ls-remote --exit-code --heads origin "refs/heads/$BRANCH" >/dev/null 2>&1; then
        echo "[FAIL] Branch '$BRANCH' is not on GitHub (or GitHub cannot be reached), so there is no build to deploy."
        echo "       To deploy the main line from here: git switch --detach origin/microservices, or set DEPLOY_BRANCH."
        return 1
    fi
}

# Prove the container really serves the Caddyfile being deployed. A deploy
# that recreated caddy from a stale mount -- or one that skipped caddy while
# its Caddyfile changed -- must not report success: the live routes are what
# the container serves, read out of the container itself.
#
# Third argument "report" (used by --dry-run) warns instead of failing.
verify_running_caddyfile() {
    local host="$1" mode="${2:-fail}" running deploy
    deploy=$(git show HEAD:Caddyfile 2>/dev/null || echo "")
    if [ -z "$deploy" ]; then
        echo "[WARN] No Caddyfile in this checkout; cannot verify what the running Caddy serves."
        return 0
    fi
    running=$(ssh $SSH_OPTS "$host" "docker exec sharedllm_caddy cat /etc/caddy/Caddyfile 2>/dev/null" || echo "")
    if [ "$running" = "$deploy" ]; then
        echo "[OK] The running Caddy serves the deployed Caddyfile."
        return 0
    fi
    if [ "$mode" = "report" ]; then
        echo "[WARN] The running Caddy does not serve the deployed Caddyfile."
        return 0
    fi
    echo "[FAIL] The running Caddy does not serve the deployed Caddyfile; the live routes are stale."
    echo "       The container serves what is at /etc/caddy/Caddyfile (a bind mount of the checkout's"
    echo "       Caddyfile). Recreate it (docker compose up -d --force-recreate caddy) or find out"
    echo "       why the new file did not reach it, then deploy again."
    return 1
}

# SSH options for robustness: auto-accept new host keys, fail on broken pipe
# Retry the connection and keep long pulls alive: a brief network drop (seen
# repeatedly on 2026-10-13) used to fail the whole deploy at one ssh call, or
# leave a remote docker pull running with nobody waiting for it.
SSH_OPTS="-o StrictHostKeyChecking=accept-new -o BatchMode=yes -o ConnectTimeout=15 -o ConnectionAttempts=4 -o ServerAliveInterval=15 -o ServerAliveCountMax=8"

# Before anything is changed or announced: is this a branch that can be deployed?
if ! resolve_deploy_branch && [ "$DRY_RUN" = false ]; then
    exit 1
fi

# Warn before anything is changed: services whose files moved but that this
# deploy does not touch (and caddy when its Caddyfile did, which is added).
DEPLOY_STEP="checking for changed-but-undeployed files"
check_changed_services "$HOST" "$DIR"

if [ "$DRY_RUN" = true ]; then
    # Both end-of-deploy checks, shown without touching anything: what the
    # running Caddy serves, and the services whose files changed but that are
    # not in the list. Everything past here would change the host.
    verify_running_caddyfile "$HOST" report
    echo "[OK] Dry run: services that would deploy: $SERVICES"
    if [ -n "${CHANGED_NOT_DEPLOYED:-}" ]; then
        echo "[WARN] Changed but not deployed: $CHANGED_NOT_DEPLOYED"
    fi
    echo "[OK] Dry run complete; nothing was changed on ${HOST}."
    exit 0
fi

# Tell admins how the deploy ended, on their phones (scripts/notify_admins.sh,
# sent to the server and run there). DEPLOY_STEP names the step in progress so
# a failure says where it stopped; the server's own [FAIL] line, if it printed
# one, is added from REMOTE_LOG.
DEPLOY_STEP="syncing config files"
REMOTE_LOG=$(mktemp "${TMPDIR:-/tmp}/deploy_remote.XXXXXX")
notify_deploy_result() {
    local status=$? commit title body priority reason wiring outcome entry page=""
    commit=$(sed -n 's/^Server now at commit: //p' "$REMOTE_LOG" 2>/dev/null | tail -1)
    [ -n "$commit" ] || commit=$(git rev-parse --short HEAD 2>/dev/null || echo "unknown")
    commit="$commit $(git log -1 --format=%s "$commit" 2>/dev/null || true)"
    # :- so an exit before DEPLOY_INTERRUPTED is set (or a harness under set -u) still reports.
    if [ -n "${DEPLOY_INTERRUPTED:-}" ]; then
        # Stopped by hand (or the machine went to sleep): say so. The EXIT
        # trap used to see status 0 here and send "Deploy finished" for a
        # deploy that never happened.
        title="Deploy stopped"
        body="Stopped while ${DEPLOY_STEP} (${commit% }); nothing after that step ran."
        priority=2
        status=130
        outcome=stopped
    elif [ "$status" -eq 0 ]; then
        title="Deploy finished"
        outcome=ok
        body="${commit% } on ${BRANCH:-unknown}. Services: ${SERVICES}"
        priority=2
        wiring=$(grep -F '[WARN] wiring:' "$REMOTE_LOG" 2>/dev/null | sed 's/^ *\[WARN\] wiring: *//' || true)
        if [ -n "$wiring" ]; then
            title="Deploy finished, with wiring warnings"
            body="${body}. Wiring: $(printf '%s' "$wiring" | head -3 | paste -sd ';' -)"
            [ "$(printf '%s\n' "$wiring" | wc -l)" -gt 3 ] && body="${body}; and more (scripts/check_stack_wiring.py)"
            priority=3
        fi
    else
        reason=$(grep -F '[FAIL]' "$REMOTE_LOG" 2>/dev/null | tail -1 | sed 's/^ *\[FAIL\] *//' || true)
        title="Deploy failed"
        outcome=failed
        body="Stopped while ${DEPLOY_STEP} (${commit% }).${reason:+ $reason}"
        priority=4
    fi
    # The app's What's new page (scripts/changelog.py) gets an entry for every
    # deploy, and a tap on the notice opens it.
    [ "$outcome" = ok ] && reason="" || reason="$body"
    # shellcheck disable=SC2029,SC2086
    entry=$(ssh $SSH_OPTS "$HOST" "cd '$DIR' && python3 - $(printf '%q ' --services "$SERVICES" --outcome "$outcome" --reason "$reason")" \
        < scripts/changelog.py | sed -n 's/^Changelog: //p') || entry=""
    if [ -n "$entry" ]; then
        page="/changelog?focus=$entry"
    else
        echo "[WARN] The changelog could not be written; the notice opens the services page."
    fi
    # SSH_OPTS splits on purpose, as on every ssh line here; the arguments are
    # quoted for the remote shell by printf %q.
    # shellcheck disable=SC2029,SC2086
    ssh $SSH_OPTS "$HOST" "cd '$DIR' && bash -s -- $(printf '%q ' "$title" "$body" "$priority" admin:deploy ${page:+"$page"})" \
        < scripts/notify_admins.sh || echo "[WARN] Could not notify admins about the deploy."
    rm -f "$REMOTE_LOG"
    exit "$status"
}
trap notify_deploy_result EXIT
DEPLOY_INTERRUPTED=""
trap 'DEPLOY_INTERRUPTED=1; exit 130' INT TERM HUP

# Sync non-git files to remote to ensure config match
for NON_GIT_FILE in "prompts/"; do
    if [ -e "$NON_GIT_FILE" ]; then
        echo "Syncing $NON_GIT_FILE to remote..."
        if [ -d "$NON_GIT_FILE" ]; then
            ssh $SSH_OPTS "$HOST" "mkdir -p '$DIR/$NON_GIT_FILE'"
            rsync -a --delete -e "ssh $SSH_OPTS" "$NON_GIT_FILE/" "$HOST:$DIR/$NON_GIT_FILE/"
        else
            ssh $SSH_OPTS "$HOST" "mkdir -p '$DIR' && cat > '$DIR/$NON_GIT_FILE'" < "$NON_GIT_FILE"
        fi
    fi
done

DEPLOY_STEP="merging .env"

# .env is SEED-ONLY: services read it once at boot to learn their settings, and
# from then on Identity's GlobalSetting rows are the runtime source of truth
# (editable in Admin > LLM & Settings). It is still synced, because a fresh host has
# never seen it and INTERNAL_SECRET, FERNET_KEY, the network URLs and PUID/PGID
# have no other source.
#
# The merge is strictly additive. A key the host already defines is left exactly
# as it is: that copy is the only record of anything deliberately set there, and
# a deploy must not revert it. Only missing keys are appended, verbatim.
if [ -e ".env" ]; then
    echo "Merging .env into the host copy (existing host values are preserved)..."
    MERGE_SCRIPT="scripts/merge_env.py"
    REMOTE_MERGE="'$DIR'/.tmp/merge_env.py"
    ssh $SSH_OPTS "$HOST" "mkdir -p '$DIR/.tmp'"
    ssh $SSH_OPTS "$HOST" "cat > $REMOTE_MERGE" < "$MERGE_SCRIPT"
    if ! ssh $SSH_OPTS "$HOST" "cd '$DIR' && python3 $REMOTE_MERGE '$DIR/.env'" < ".env"; then
        echo "[FAIL] Could not merge .env on the host. The host's copy was left alone."
        echo "       Everything set there is still intact; fix the merge and redeploy."
        exit 1
    fi
    ssh $SSH_OPTS "$HOST" "rm -f $REMOTE_MERGE" || true
else
    echo "[WARN] No local .env to merge. The host keeps whatever it already has."
fi

echo "Deploying to $HOST:$DIR"

echo "Branch: $BRANCH"

DEPLOY_STEP="waiting for the CI image build"

# Wait for GitHub Actions to build the commit we are about to deploy. This runs
# after the branch is resolved so it honours DEPLOY_BRANCH and a detached HEAD,
# and it names the SHA so a newer push landing mid-deploy cannot be mistaken
# for this one.
#
# That is the newest commit touching what build-images.yml builds from (its
# `paths` filter), not HEAD: a docs-only HEAD gets no image build at all, and
# waiting for one hung every deploy for 15 minutes before failing.
EXPECT_SHA=$(git log -1 --format=%H HEAD -- services docker docker-compose.yml Caddyfile \
    tools .github/workflows/build-images.yml 2>/dev/null || echo "")
[ -n "$EXPECT_SHA" ] || EXPECT_SHA=$(git rev-parse HEAD 2>/dev/null || echo "")
if [ -n "$EXPECT_SHA" ]; then
    wait_for_build "$BRANCH" "$EXPECT_SHA"
else
    echo "[FAIL] Could not resolve the commit being deployed; refusing to deploy an unverified build."
    exit 1
fi

DEPLOY_STEP="syncing the APK"

# Check if a latest Android APK artifact is available from CI and sync it to update directory
if command -v gh >/dev/null 2>&1; then
    echo "Checking for latest Android APK artifact from CI..."
    APK_RUN_ID=$(gh run list --workflow=android-build.yml --branch="$BRANCH" --limit 5 --json databaseId,status,conclusion --jq '.[] | select(.conclusion=="success") | .databaseId' 2>/dev/null | head -1 || true)
    if [ -n "$APK_RUN_ID" ]; then
    echo "Downloading APK artifact from CI run $APK_RUN_ID..."
    mkdir -p .tmp/apk
    rm -rf .tmp/apk/*
    # Prefer signed release APK; fall back to debug (also signed with release.keystore)
    if gh run download "$APK_RUN_ID" -n jarvis-os-release-apk -D .tmp/apk 2>/dev/null; then
        APK_SRC=$(ls .tmp/apk/*.apk 2>/dev/null | head -1)
    elif gh run download "$APK_RUN_ID" -n jarvis-os-debug-apk -D .tmp/apk 2>/dev/null; then
        APK_SRC=$(ls .tmp/apk/*.apk 2>/dev/null | head -1)
    else
        APK_SRC=""
    fi
    if [ -n "${APK_SRC:-}" ] && [ -f "$APK_SRC" ]; then
        echo "Syncing APK ($APK_SRC) to remote $HOST:$DIR/data/app_updates/..."
        ssh $SSH_OPTS "$HOST" "mkdir -p '$DIR/data/app_updates'"
        rsync -a -e "ssh $SSH_OPTS" "$APK_SRC" "$HOST:$DIR/data/app_updates/jarvis-os.apk"
        echo "[OK] Latest APK synced to remote update server."
    fi
    fi
fi

DEPLOY_STEP="syncing the Windows installer"

# The family PC installer (agent/jarvis-guard), like the APK: the latest green
# "Windows Guard Build" artifact on this branch (exe, its SHA-256, install.ps1,
# uninstall.ps1, README), checked against its own hash, zipped for one download,
# and copied to data/app_updates/windows/ with a version.json. The gateway serves
# it to parents who manage devices only (GET /api/app-updates/windows/...).
# A missing artifact skips this step; a hash that does not match fails the deploy.
if command -v gh >/dev/null 2>&1; then
    echo "Checking for the latest Windows installer artifact from CI..."
    WIN_RUN=$(gh run list --workflow=windows-build.yml --branch="$BRANCH" --limit 10 \
        --json databaseId,conclusion,headSha,createdAt \
        --jq '[.[] | select(.conclusion=="success")][0] | "\(.databaseId) \(.headSha) \(.createdAt)"' 2>/dev/null || true)
    WIN_RUN_ID=$(echo "$WIN_RUN" | awk '{print $1}')
    WIN_SHA=$(echo "$WIN_RUN" | awk '{print $2}')
    WIN_AT=$(echo "$WIN_RUN" | awk '{print $3}')
    if [ -n "$WIN_RUN_ID" ] && [ "$WIN_RUN_ID" != "null" ]; then
        WIN_TMP=.tmp/winguard
        rm -rf "$WIN_TMP" && mkdir -p "$WIN_TMP"
        if gh run download "$WIN_RUN_ID" -n jarvis-guard-windows -D "$WIN_TMP" 2>/dev/null && [ -f "$WIN_TMP/jarvis-guard.exe" ]; then
            WIN_HASH=$( (sha256sum "$WIN_TMP/jarvis-guard.exe" 2>/dev/null || shasum -a 256 "$WIN_TMP/jarvis-guard.exe") | awk '{print $1}')
            if [ -f "$WIN_TMP/jarvis-guard.exe.sha256" ] && [ "$(awk '{print $1}' "$WIN_TMP/jarvis-guard.exe.sha256")" != "$WIN_HASH" ]; then
                echo "[FAIL] The Windows installer from CI run $WIN_RUN_ID does not match its own SHA-256; not publishing it."
                exit 1
            fi
            # The version the build was made from (the csproj at that commit), else this checkout's.
            WIN_VERSION=$( (git show "$WIN_SHA:agent/jarvis-guard/jarvis-guard.csproj" 2>/dev/null || cat agent/jarvis-guard/jarvis-guard.csproj) \
                | sed -n 's:.*<Version>\(.*\)</Version>.*:\1:p' | head -1)
            printf '{\n  "version": "%s",\n  "exe_sha256": "%s",\n  "git_sha": "%s",\n  "built_at": "%s",\n  "ci_run": "%s"\n}\n' \
                "${WIN_VERSION:-unknown}" "$WIN_HASH" "$WIN_SHA" "$WIN_AT" "$WIN_RUN_ID" > "$WIN_TMP/version.json"
            ( cd "$WIN_TMP" && python3 -m zipfile -c jarvis-guard-windows.zip \
                $(ls jarvis-guard.exe jarvis-guard.exe.sha256 install.ps1 uninstall.ps1 README.md 2>/dev/null) )
            ssh $SSH_OPTS "$HOST" "mkdir -p '$DIR/data/app_updates/windows'"
            rsync -a --delete -e "ssh $SSH_OPTS" "$WIN_TMP/" "$HOST:$DIR/data/app_updates/windows/"
            echo "[OK] Windows installer ${WIN_VERSION:-unknown} (${WIN_SHA:0:8}, sha256 ${WIN_HASH:0:12}...) synced to the update server."
        else
            echo "[WARN] Could not download the jarvis-guard-windows artifact from CI run $WIN_RUN_ID (expired?); the server keeps the installer it has."
        fi
    else
        echo "[WARN] No successful Windows Guard Build on $BRANCH; the server keeps the installer it has."
    fi
fi

DEPLOY_STEP="updating the server (pull, restart, health check, OTA bundle)"

# shellcheck disable=SC2087
if ssh $SSH_OPTS "$HOST" << EOF | tee "$REMOTE_LOG"
    cd "$DIR"

    # Detect Docker user/group IDs dynamically (not hardcoded)
    export PUID=\$(id -u)
    export PGID=\$(id -g)
    export DOCKER_GID=\$(getent group docker | cut -d: -f3)
    if [ -z "\$DOCKER_GID" ]; then
        export DOCKER_GID=\$(stat -c '%g' /var/run/docker.sock 2>/dev/null)
    fi
    if [ -z "\$DOCKER_GID" ]; then
        echo "[FAIL] Cannot determine Docker group GID. 'docker' group or socket missing?"
        exit 1
    fi
    echo "[OK] Detected PUID=\$PUID PGID=\$PGID DOCKER_GID=\$DOCKER_GID"

    # Write detected values into .env so docker-compose reads them
    if grep -q '^PUID=' .env; then
        sed -i "s/^PUID=.*/PUID=\$PUID/" .env
    else
        echo "PUID=\$PUID" >> .env
    fi
    if grep -q '^PGID=' .env; then
        sed -i "s/^PGID=.*/PGID=\$PGID/" .env
    else
        echo "PGID=\$PGID" >> .env
    fi
    if grep -q '^DOCKER_GID=' .env; then
        sed -i "s/^DOCKER_GID=.*/DOCKER_GID=\$DOCKER_GID/" .env
    else
        echo "DOCKER_GID=\$DOCKER_GID" >> .env
    fi
    echo "[OK] Updated .env with PUID=\$PUID PGID=\$PGID DOCKER_GID=\$DOCKER_GID"

    # Prune pycache using Docker to bypass root permission issues BEFORE git ops
    echo "Pruning __pycache__ via Docker..."
    if [ -d "app" ]; then
        docker run --rm -v "\$(pwd)/app:/app" -w /app alpine find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null
    fi
    # Prune root-owned test reports/directory that block git reset
    echo "Pruning root-owned test reports..."
    docker run --rm -v "\$(pwd)/data:/data" alpine sh -c "rm -rf /data/tests" 2>/dev/null

    echo "Fetching latest code..."
    git fetch origin

    # Ensure we are on the correct branch and sync hard
    git checkout $BRANCH || git checkout -b $BRANCH origin/$BRANCH
    git reset --hard origin/$BRANCH
    git pull origin $BRANCH

    # Say the resulting commit out loud. A silent no-op here is what let the
    # server sit on a months-old commit while deploys reported success.
    DEPLOYED_SHA=\$(git rev-parse --short HEAD 2>/dev/null || echo "unknown")
    echo "Server now at commit: \$DEPLOYED_SHA"

    # A name that is not in the compose file does not fail just itself: docker
    # compose rejects the whole invocation ("no such service: cast_watch") and
    # both the pull and the recreate do nothing, so the deploy then fails
    # verification with every service still on its old image. Checked here,
    # where the .env the compose file needs is present, and before anything is
    # pulled or recreated.
    UNKNOWN=""
    for service in $SERVICES; do
        docker compose config --services 2>/dev/null | grep -qx "\$service" || UNKNOWN="\$UNKNOWN \$service"
    done
    if [ -n "\$UNKNOWN" ]; then
        echo "[FAIL] Not a service in docker-compose.yml:\$UNKNOWN"
        echo "       Compose would refuse the whole deploy. Known services:"
        docker compose config --services 2>/dev/null | tr '\\n' ' ' | fold -s -w 100 | sed 's/^/       /'
        echo ""
        exit 1
    fi

    echo "Pulling latest images from GHCR and starting Docker containers..."
    # Scoped to the services this deploy rebuilt. With no service names this
    # recreates every container in the project, including unrelated wsbox-*
    # ones, so each deploy briefly takes the whole stack down and services that
    # had not changed at all throw connection errors while they restart.
    # shellcheck disable=SC2086
    docker compose pull $SERVICES

    # Pin each named service to the image CI built for this exact commit, when
    # that tag exists. Tagging is not ordered: a build for an older commit can
    # finish after this commit's build and leave ":latest" pointing at the
    # older image, which is how a deploy can pull the previous build while
    # reporting success. The SHA tag cannot be overwritten that way, so it is
    # what we go by; "latest" is only a fallback for services this commit did
    # not change, which CI therefore never retagged.
    # CI tags an image with "git rev-parse --short HEAD", whose length is the
    # repository's core.abbrev and can differ from this clone's: a runner's
    # fresh clone shortened 5dc10f9ac to 5dc10f9, while a developer clone with
    # every branch holds enough look-alike objects to need 5dc10f9a. Asking for
    # one fixed width therefore never matched and every deploy quietly fell back
    # to :latest, which is exactly the tag the SHA tag exists to distrust. Try
    # the prefixes longest-last until one exists.
    FULL_SHA=\$(git rev-parse HEAD 2>/dev/null || true)
    if [ -n "$SERVICES" ] && [ -n "\$FULL_SHA" ]; then
        for service in $SERVICES; do
            # Upstream images (ntfy, redis, nominatim) have no SHA tags.
            docker compose config --images "\$service" 2>/dev/null | grep -q "/sharedllm-" || continue
            repo="ghcr.io/jmiahman1/sharedllm-\$service"
            pinned=""
            for candidate in \${FULL_SHA:0:7} \${FULL_SHA:0:8} \${FULL_SHA:0:12}; do
                if docker pull -q "\$repo:\$candidate" >/dev/null 2>&1; then
                    docker tag "\$repo:\$candidate" "\$repo:latest"
                    pinned="\$candidate"
                    echo "Pinned \$service to \$candidate"
                    break
                fi
            done
            if [ -n "\$pinned" ]; then
                continue
            fi
            # This commit changed nothing this image is built from (a
            # compose-only or docs-only push), so CI never retagged it. Pull
            # :latest rather than trusting whatever the local daemon holds:
            # a stale local :latest is how a recreate once came up on an
            # image four hours older than the one in the registry.
            if docker pull -q "\$repo:latest" >/dev/null 2>&1; then
                echo "[WARN] No image tagged with \${FULL_SHA:0:7} for \$service; refreshed :latest from the registry."
            else
                echo "[WARN] No image tagged with \${FULL_SHA:0:7} for \$service; could not reach the registry, using the local :latest."
            fi
        done
    fi

    # Record what each service is running right now, so a failed health check
    # can put it back. The image ID is used rather than a tag: a later build can
    # retag ":latest", but nothing can change what a running container points at.
    PREVIOUS_FILE=/tmp/sharedllm-deploy-previous
    : > "\$PREVIOUS_FILE"
    for service in $SERVICES; do
        previous=\$(docker inspect --format '{{.Image}}' "sharedllm_\$service" 2>/dev/null || true)
        [ -n "\$previous" ] && echo "\$service \$previous" >> "\$PREVIOUS_FILE"
    done

    # Put the previous images back. Every failure path below calls this, so a
    # bad deploy leaves the stack on the last working build rather than on a
    # broken one with the operator left to work out what it used to be.
    roll_back() {
        [ -s "\$PREVIOUS_FILE" ] || return 0
        echo "[..] Rolling back to the images that were running before this deploy:"
        while read -r service image; do
            repo="ghcr.io/jmiahman1/sharedllm-\$service"
            if docker tag "\$image" "\$repo:latest" 2>/dev/null; then
                echo "     \$service -> \$image"
            else
                echo "     [WARN] Could not retag \$service back to \$image"
            fi
        done < "\$PREVIOUS_FILE"
        # shellcheck disable=SC2086
        docker compose up -d --force-recreate $SERVICES
    }

    # Jarvis is updating: while this file says so the app shows a banner
    # instead of a silent pause. Caddy serves it at /api/deploy-status, so it
    # answers while the services restart. Cleared on every exit from here on
    # (success, failure or rollback); the app also ignores one older than 15
    # minutes, in case this session dies before it can clear it. "app" says
    # whether the web app itself is in this deploy (a browser can reload).
    mkdir -p data/deploy_status
    # Created here, as the deploying user, so the gateway (PUID) can write its
    # trainer reports; a directory Docker creates for a bind mount is root's.
    mkdir -p data/trainer
    # What family chat messages were sent with (hearts, confetti): same reason.
    mkdir -p data/chat_effects
    # Frameo frame keys/config and retry queue (volume-backed; owned by PUID).
    mkdir -p data/frames
    # The wake-word clips (children's voice, kept on this server): same reason.
    # A folder an earlier deploy let Docker create as root is handed over when
    # this user may, so a fresh host records on its first try.
    mkdir -p data/wake_voice
    if [ ! -w data/wake_voice ]; then
        chown "\$PUID:\$PGID" data/wake_voice 2>/dev/null \
            || echo "[WARN] data/wake_voice is not writable by PUID; the gateway will report recordings disabled."
    fi
    deploy_status() {
        printf '{"updating": %s, "at": %s, "app": %s}\n' "\$1" "\$(date +%s)" "\$2" > data/deploy_status/.status.json.tmp \
            && mv -f data/deploy_status/.status.json.tmp data/deploy_status/status.json \
            || echo "[WARN] Could not write the deploy status for the app's banner."
    }
    UI_IN_DEPLOY=false
    case " $SERVICES " in *" ui "*) UI_IN_DEPLOY=true ;; esac
    deploy_status true \$UI_IN_DEPLOY
    trap 'deploy_status false \$UI_IN_DEPLOY' EXIT

    # shellcheck disable=SC2086
    # NO --remove-orphans: it deletes any container missing from this checkout's
    # compose file, including another author's uncommitted service. A deploy
    # should never remove a container nobody asked it to touch.
    docker compose up -d --force-recreate $SERVICES

    # The push server (docs/PUSH.md) is an upstream image no commit rebuilds,
    # so no derived service list names it. Start it if it is not running (a
    # first deploy, or after a reboot) or its compose entry changed; otherwise
    # this does nothing. ntfy/server.yml edits need: docker compose restart ntfy
    docker compose up -d ntfy || echo "[WARN] Could not start ntfy; phone notifications wait for it."

    echo "Waiting for application startup..."
    # Monitor logs for success or failure
    # Timeout after 120 seconds
    TIMEOUT=120
    ELAPSED=0
    SUCCESS=0

    # Check logs until success message or timeout
    # NOTE: this heredoc uses unquoted EOF, so EVERY dollar below must be backslash-escaped
    # to evaluate on the REMOTE host. Bare expansions evaluate LOCALLY and break the deploy.
    GATEWAY_CONTAINER=\$(docker ps --filter 'name=sharedllm_gateway' --format '{{.Names}}' | head -1)
    if [ -z "\$GATEWAY_CONTAINER" ]; then
        echo "[WARN] Gateway container not found via 'docker ps'; defaulting to 'sharedllm_gateway'."
        GATEWAY_CONTAINER="sharedllm_gateway"
    fi

    # A recreate removes the old container before the new one registers, so
    # wait for it to exist again instead of reading logs from a name that is
    # (briefly) gone. That read used to abort the whole deploy.
    CONTAINER_WAIT=0
    while [ \$CONTAINER_WAIT -lt 120 ]; do
        if docker ps -a --filter "name=\$GATEWAY_CONTAINER" --format '{{.Names}}' | grep -q .; then
            break
        fi
        sleep 2
        let CONTAINER_WAIT=CONTAINER_WAIT+2
    done

    # Poll the gateway's own HTTP health endpoint, not its logs.
    #
    # Grepping \`docker logs --tail 200\` for "Application startup complete"
    # only works if the gateway was just created: the banner is printed once at
    # boot and scrolls out of the tail after a few hundred lines of request
    # logging. Now that the recreate is scoped to \$SERVICES, a gateway-only
    # change is the common case and the banner may be long gone -- so the gate
    # could never pass. Port 11435 is published on the host, so /health is
    # answerable whether or not the gateway was recreated in this deploy.
    GATEWAY_HEALTH_URL="http://127.0.0.1:11435/health"

    while [ \$ELAPSED -lt \$TIMEOUT ]; do
        # 000 means the port is not accepting yet, which is exactly the
        # "still starting" case -- keep waiting rather than failing.
        if [ "\$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 \$GATEWAY_HEALTH_URL 2>/dev/null)" = "200" ]; then
            echo "[OK] Application started successfully!"
            SUCCESS=1
            break
        fi

        # Check for immediate failure (Traceback)
        if docker logs --tail 20 \$GATEWAY_CONTAINER 2>&1 | grep -q "Traceback"; then
            echo "[FAIL] Application failed to start! Traceback detected."
            docker logs --tail 20 \$GATEWAY_CONTAINER 2>&1 || true
            roll_back
            exit 1
        fi

        sleep 2
        let ELAPSED=ELAPSED+2
        echo -n "."
    done

    echo ""
    if [ \$SUCCESS -eq 0 ]; then
        echo "[FAIL] Timeout waiting for application startup at \$GATEWAY_HEALTH_URL."
        echo "Last 20 lines of logs:"
        docker logs --tail 20 \$GATEWAY_CONTAINER 2>&1 || echo "(no logs available for \$GATEWAY_CONTAINER)"
        roll_back
        exit 1
    fi

    # Verify execution container is running (not stuck in Created)
    EXEC_CONTAINER=\$(docker ps --filter 'name=sharedllm_execution' --format '{{.Names}}' | head -1)
    if [ -z "\$EXEC_CONTAINER" ]; then
        echo "[FAIL] Execution container not found! Compose may have left it in Created state."
        docker ps -a --filter 'name=execution' --format '{{.Names}} {{.Status}}'
        roll_back
        exit 1
    fi
    echo "[OK] Execution container (\$EXEC_CONTAINER) is running."

    # Report the revision every deployed service is running, for the local
    # verify_deployed_revisions check.
    for service in $SERVICES; do
        if ! docker compose config --images "\$service" 2>/dev/null | grep -q "/sharedllm-"; then
            echo "REVISION \$service upstream"
            continue
        fi
        rev=\$(docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "sharedllm_\$service" 2>/dev/null || true)
        echo "REVISION \$service \${rev:-none}"
    done

    # Reclaim space from the images this deploy just superseded.
    #
    # Every build on the server leaves the previous image behind as an untagged
    # layer, and on the production host that accumulated to 484 images / 529 GB:
    # the disk hit 100% and a build failed with "No space left on device". Only
    # *dangling* images are removed, so every image a running container uses is
    # untouched. The build cache is pruned the same way, but only once it is a
    # day old so a follow-up deploy can still reuse recent layers.
    echo "Pruning dangling images and stale build cache..."
    docker image prune -f
    docker builder prune -f --filter until=24h || true
    df -h / | tail -1

    # Stage OTA web update bundle and version info for in-app mobile updates.
    #
    # The advertised git_sha MUST be the SHA baked into the bundle we publish.
    # Deriving it from the server's git HEAD instead lets metadata and bundle
    # drift apart, and the mobile app then downloads, applies, restarts, and
    # still sees itself as out of date: an endless reload loop.
    UI_CONTAINER=\$(docker ps --filter 'name=sharedllm_ui' --format '{{.Names}}' | head -1)
    if [ -n "\$UI_CONTAINER" ]; then
        echo "Staging OTA update bundle from \$UI_CONTAINER to data/app_updates..."
        mkdir -p data/app_updates
        if ! docker cp "\$UI_CONTAINER:/usr/share/nginx/html/bundle.zip" data/app_updates/bundle.zip; then
            echo "[FAIL] Could not copy bundle.zip out of \$UI_CONTAINER."
            echo "       Refusing to publish stale OTA metadata (would reload-loop the mobile app)."
            exit 1
        fi
        if ! docker cp "\$UI_CONTAINER:/usr/share/nginx/html/version.json" data/app_updates/.bundle_version.json; then
            echo "[FAIL] Could not copy version.json out of \$UI_CONTAINER."
            exit 1
        fi

        BUNDLE_SHA=\$(python3 -c "import json;print(json.load(open('data/app_updates/.bundle_version.json')).get('git_sha') or json.load(open('data/app_updates/.bundle_version.json')).get('gitSha') or 'unknown')")
        BUNDLE_VERSION=\$(python3 -c "import json;print(json.load(open('data/app_updates/.bundle_version.json')).get('version') or json.load(open('services/ui/package.json')).get('version') or '0.0.0')")
        if [ "\$BUNDLE_SHA" = "unknown" ] || [ -z "\$BUNDLE_SHA" ]; then
            echo "[FAIL] Built UI bundle has no git_sha (was GIT_SHA passed as a build arg?)."
            echo "       Refusing to publish an unidentifiable bundle."
            exit 1
        fi
        CURRENT_SHA=\$(git rev-parse --short HEAD 2>/dev/null || echo "unknown")
        if [ "\$BUNDLE_SHA" != "\$CURRENT_SHA" ]; then
            echo "[WARN] Deployed UI bundle is \$BUNDLE_SHA but the checkout is at \$CURRENT_SHA."
            echo "       Publishing \$BUNDLE_SHA (what clients actually receive)."
        fi

        BUILD_TIME=\$(date -u +%Y-%m-%dT%H:%M:%SZ)
        # Deliberately NO apk_version_code here. The gateway reads the version
        # code out of the APK it actually serves, so writing a number parsed
        # from build.gradle would just reintroduce the drift that made a
        # correctly-installed app look permanently out of date.
        cat << JSON_EOF > data/app_updates/version.json
{
  "version": "\$BUNDLE_VERSION",
  "git_sha": "\$BUNDLE_SHA",
  "build_timestamp": "\$BUILD_TIME",
  "release_notes": "Jarvis OS Over-The-Air Update"
}
JSON_EOF
        rm -f data/app_updates/.bundle_version.json
        echo "[OK] Published OTA bundle \$BUNDLE_SHA (version \$BUNDLE_VERSION)."
    fi
EOF
then
    DEPLOY_STEP="verifying image revisions"
    # shellcheck disable=SC2086
    if ! verify_deployed_revisions "${BUILT_SHA:-}" "$REMOTE_LOG" $SERVICES; then
        echo "[FAIL] Deployment Failed: a service is not running the image CI built (see above)."
        exit 1
    fi

    # The live routes are what the caddy container serves: prove it has the
    # file being deployed before anything is called successful.
    DEPLOY_STEP="verifying the running Caddy serves the new Caddyfile"
    if ! verify_running_caddyfile "$HOST"; then
        exit 1
    fi
    # A deploy is when the Docker network gets rebuilt, and on 2026-12-10 that
    # left old container addresses in Identity's settings and in the server-only
    # data/execution-resolv.conf: texts and Home Assistant broke with every
    # health check green. scripts/check_stack_wiring.py fails on a stale address
    # and warns on anything a host-network service cannot reach; the warnings
    # go into the admins' deploy notice.
    DEPLOY_STEP="checking the stack's wiring"
    # shellcheck disable=SC2029,SC2086
    # The same check also runs daily from cron (scripts/wiring_check_daily.sh),
    # for changes made outside a deploy; --install keeps that cron line in place.
    if ! ssh $SSH_OPTS "$HOST" "cd '$DIR' && python3 scripts/check_stack_wiring.py; rc=\$?; scripts/wiring_check_daily.sh --install || echo '[WARN] wiring: could not schedule the daily check'; exit \$rc" | tee -a "$REMOTE_LOG"; then
        # Not added to REMOTE_LOG: the admins' notice names the last [FAIL] there,
        # which is the wiring line saying which address is stale.
        echo "[FAIL] Deployment Failed: a stale service address is left over (see the wiring lines above)."
        exit 1
    fi
    # A page that opens does not prove the services work: refused notices were
    # only visible in the logs. Every service is read, not only the deployed
    # ones, because the others call them. The lines go into the admins' notice.
    DEPLOY_STEP="reading the logs of every service"
    # shellcheck disable=SC2029,SC2086
    ssh $SSH_OPTS "$HOST" "cd '$DIR' && python3 scripts/check_service_logs.py --settle 60 --since 3m" | tee -a "$REMOTE_LOG" \
        || echo "[WARN] logs: the services' logs could not be read"
    # The phone app loads map tiles cross-origin (its pages come from
    # https://localhost). On 2026-12-11 a doubled CORS header made every phone's
    # map black while desktop browsers looked fine; this asks the way the app does.
    DEPLOY_STEP="checking the phones can load the map"
    # shellcheck disable=SC2029,SC2086
    if ! ssh $SSH_OPTS "$HOST" "cd '$DIR' && python3 scripts/check_map_tiles.py" | tee -a "$REMOTE_LOG"; then
        echo "[FAIL] Deployment Failed: phones cannot load the map (see the map tiles lines above)."
        exit 1
    fi
    # The last line of a successful deploy: services whose files changed but
    # that this deploy did not touch (warned about at the start too).
    if [ -n "${CHANGED_NOT_DEPLOYED:-}" ]; then
        echo "[WARN] Changed but not deployed: $CHANGED_NOT_DEPLOYED"
    fi
    echo "[OK] Deployment Verification Successful."
else
    echo "[FAIL] Deployment Failed."
    exit 1
fi
}
exit
