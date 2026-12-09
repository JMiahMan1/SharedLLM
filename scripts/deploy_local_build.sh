#!/bin/bash
# deploy_local_build.sh
# Usage: ./deploy_local_build.sh [user@host] [service...]
#
# Builds docker images LOCALLY on the remote server (bypassing GHCR and
# GitHub Actions, which may be down) and redeploys the stack.
# All docker commands run on the remote host; nothing is built on localhost.
#
# Defaults to the services changed by the two most recent commits; pass
# explicit service names to override.

set -euo pipefail

HOST="${1:-${DEPLOY_HOST:?pass user@host or set DEPLOY_HOST}}"
# Relative paths resolve in the remote user's home directory.
DIR="${DEPLOY_DIR:-SharedLLM}"
SSH_OPTS="-o StrictHostKeyChecking=accept-new -o BatchMode=yes -o ConnectTimeout=10"

if [ $# -ge 2 ]; then
    SERVICES="${@:2}"
else
    # Derive changed services from the last two commits (services/<name>/...)
    SERVICES=$(git diff --name-only HEAD~2..HEAD -- 'services/*/*.py' 2>/dev/null \
        | sed -n 's|^services/\([^/]*\)/.*|\1|p' | sort -u | tr '\n' ' ')
    if [ -z "$SERVICES" ]; then
        SERVICES="gateway identity workspace_runtime"
    fi
fi
echo "[OK] Services to build on ${HOST}: $SERVICES"

BRANCH=$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo "main")
echo "[OK] Branch: $BRANCH"

# The UI image bakes in the gateway URL that a brand-new install should use.
# CI supplies it from the repository variable VITE_DEFAULT_SERVER_URL; a local
# build must pass the same value, because the Dockerfile rejects an empty one.
UI_DEFAULT_SERVER_URL="${VITE_DEFAULT_SERVER_URL:-}"

# Sync non-git files so config matches local (same as deploy_remote.sh)
#
# .env is EXCLUDED on purpose. It is untracked and gitignored, so the host's
# copy is the only record of anything set on the host -- LAN addresses, the
# internal secret, host-only overrides. Copying the local file over it silently
# destroyed those on every deploy, and `cat >` cannot merge: it truncates.
# Deploy .env deliberately, by hand, when you actually mean to.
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

if [ -e ".env" ]; then
    # Not fatal: the host keeps running on whatever .env it already has.
    echo "[SKIP] .env not synced -- host settings are preserved. Copy it by hand if it must change."
fi

echo "Deploying to $HOST:$DIR"

# shellcheck disable=SC2087
ssh $SSH_OPTS "$HOST" << EOF
    cd "$DIR"
    set -euo pipefail

    # Written into the remote script here so the value comes from the caller,
    # not from whatever the server's own environment happens to hold.
    UI_DEFAULT_SERVER_URL='${UI_DEFAULT_SERVER_URL}'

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
        docker run --rm -v "\$(pwd)/app:/app" -w /app alpine find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
    fi
    # Prune root-owned test reports/directory that block git reset
    echo "Pruning root-owned test reports..."
    docker run --rm -v "\$(pwd)/data:/data" alpine sh -c "rm -rf /data/tests" 2>/dev/null || true

    echo "Fetching latest code..."
    git fetch origin

    # Ensure we are on the correct branch and sync hard
    git checkout $BRANCH || git checkout -b $BRANCH origin/$BRANCH
    git reset --hard origin/$BRANCH
    git pull origin $BRANCH

    echo "Building images locally on server..."
    for SVC in $SERVICES; do
        # UI is built with services/ui as context (matches CI and docker-compose);
        # other services use the repo root as context.
        UI_BUILD_ARGS=()
        if [ "\$SVC" = "ui" ]; then
            BUILD_CONTEXT="services/\$SVC"
            if [ -z "\$UI_DEFAULT_SERVER_URL" ]; then
                echo "[FAIL] Set VITE_DEFAULT_SERVER_URL (for example https://jarvis.example.com) before deploying ui."
                exit 1
            fi
            UI_BUILD_ARGS+=(--build-arg "VITE_DEFAULT_SERVER_URL=\$UI_DEFAULT_SERVER_URL")
        else
            BUILD_CONTEXT="."
        fi
        echo "=== Building sharedllm-\$SVC ==="
        docker build \
            --build-arg GIT_SHA=\$(git rev-parse --short HEAD) \
            --build-arg BUILD_DATE=\$(date -u +%Y-%m-%dT%H:%M:%SZ) \
            --build-arg SERVICE_NAME=\$SVC \
            "\${UI_BUILD_ARGS[@]}" \
            -t ghcr.io/jmiahman1/sharedllm-\$SVC:latest \
            -f services/\$SVC/Dockerfile "\$BUILD_CONTEXT"
        echo "[OK] Built sharedllm-\$SVC"
    done

    # Wake-word clips live on a bind mount: create the folder here, as the
    # deploying user (PUID), because Docker creates a missing one as root and
    # the gateway (PUID) then cannot record. Hand over a root-owned leftover
    # from an earlier deploy when this user may.
    mkdir -p data/wake_voice
    if [ ! -w data/wake_voice ]; then
        chown "\$PUID:\$PGID" data/wake_voice 2>/dev/null \
            || echo "[WARN] data/wake_voice is not writable by PUID; the gateway will report recordings disabled."
    fi

    echo "Starting containers (no GHCR pull)..."
    # Only the services that were rebuilt. With no service names,
    # \`docker compose up --force-recreate\` recreates every container in the
    # project -- including unrelated wsbox-* ones -- so each deploy briefly
    # took the whole stack down and dumped a burst of connection errors across
    # services that had not changed at all.
    # Deliberately NO --remove-orphans. Compose reads the compose file in the
    # checkout it deploys from, so any container that is not in *that* file gets
    # deleted as an orphan -- including one another author added but has not
    # committed, or anything started by hand. A deploy should never be able to
    # remove a container nobody asked it to touch.
    # shellcheck disable=SC2086
    docker compose up -d --force-recreate --pull never $SERVICES

    echo "Waiting for application startup..."
    TIMEOUT=180
    ELAPSED=0
    SUCCESS=0

    # Poll the gateway's own HTTP health endpoint, not its logs.
    #
    # This used to grep for "Application startup complete" in
    # \`docker logs --tail 200\`, which only works if the gateway was just
    # created: the banner is printed once at boot, and after a few hundred
    # lines of request logging it has scrolled out of the tail. Before the
    # recreate was scoped to \$SERVICES, every deploy recreated the whole
    # stack, so the log was always fresh and the check always passed -- it was
    # masking itself. Scoping the recreate exposed it, and every non-gateway
    # deploy then failed its readiness gate.
    GATEWAY_HEALTH_URL="http://127.0.0.1:11435/health"
    GATEWAY_CONTAINER=\$(docker ps --filter 'name=sharedllm_gateway' --format '{{.Names}}' | head -1 || echo "sharedllm_gateway")
    while [ \$ELAPSED -lt \$TIMEOUT ]; do
        # 000 means the port is not accepting yet, which is exactly the
        # "still starting" case -- keep waiting rather than failing.
        if [ "\$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 \$GATEWAY_HEALTH_URL 2>/dev/null)" = "200" ]; then
            echo "[OK] Application started successfully!"
            SUCCESS=1
            break
        fi

        if docker logs --tail 20 \$GATEWAY_CONTAINER 2>&1 | grep -q "Traceback"; then
            echo "[FAIL] Application failed to start! Traceback detected."
            docker logs --tail 20 \$GATEWAY_CONTAINER
            exit 1
        fi

        sleep 2
        ELAPSED=\$((ELAPSED + 2))
        echo -n "."
    done

    echo ""
    if [ \$SUCCESS -eq 0 ]; then
        echo "[FAIL] Timeout waiting for application startup at \$GATEWAY_HEALTH_URL."
        echo "Last 20 lines of logs:"
        docker logs --tail 20 \$GATEWAY_CONTAINER
        exit 1
    fi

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

echo "[DONE] Local-build deployment to $HOST finished."
