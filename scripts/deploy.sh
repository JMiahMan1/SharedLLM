#!/usr/bin/env bash
# =============================================================================
# SharedLLM Deploy Script
# Runs after every successful git pull to restart the application stack.
# Can also be run manually: bash scripts/deploy.sh
# Server: ai.local (ai.local)
# =============================================================================
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_FILE="$REPO_DIR/data/deploy.log"
# Ensure log dir exists
mkdir -p "$REPO_DIR/data"

log() {
    local msg="[$(date '+%Y-%m-%d %H:%M:%S')] $*"
    echo "$msg"
    echo "$msg" >> "$LOG_FILE"
}

# Detect IDs for Docker
export PUID=$(id -u)
export PGID=$(id -g)
export DOCKER_GID=$(getent group docker | cut -d: -f3)

# Fallback if DOCKER_GID is empty (e.g. group not found)
if [ -z "$DOCKER_GID" ]; then
    DOCKER_GID=$(stat -c '%g' /var/run/docker.sock 2>/dev/null || echo 980)
fi

# Pre-flight check: ensure critical environment variables are injected
if [ -z "${INTERNAL_SECRET:-}" ]; then
    if [ -f "$REPO_DIR/.env" ]; then
        # Extract INTERNAL_SECRET without sourcing (backticks in .env cause bash to interpret as commands)
        INTERNAL_SECRET=$(grep '^INTERNAL_SECRET=' "$REPO_DIR/.env" | head -1 | sed 's/^INTERNAL_SECRET=//;s/^"//;s/"$//')
    fi
fi

if [ -z "${INTERNAL_SECRET:-}" ]; then
    echo "FATAL: INTERNAL_SECRET is not set in the environment or .env file!"
    exit 1
fi

COMPOSE="docker compose"

# --- Volume Permission Guard ---
# If running as a non-root user, ensure named volumes are writable by that user.
if [ "$PUID" != "0" ]; then
    log "Ensuring volume permissions for user $PUID:$PGID..."
    # Project prefix is usually the lowercase directory name
    PROJECT_PREFIX="sharedllm"
    VOLUMES=("identity_db" "chroma_data" "logging_data" "workspace_runtime_data" "redis_data")
    for VOL in "${VOLUMES[@]}"; do
        FULL_VOL_NAME="${PROJECT_PREFIX}_${VOL}"
        log "Fixing permissions for volume: $FULL_VOL_NAME"
        docker run --rm -v "$FULL_VOL_NAME:/data" busybox sh -c "chown -R $PUID:$PGID /data && chmod -R 775 /data" 2>/dev/null || true
    done
fi



cd "$REPO_DIR"

log "========================================="
log "SharedLLM Deployment System"
log "Branch: $(git rev-parse --abbrev-ref HEAD)"
log "Commit: $(git rev-parse --short HEAD)"
log "========================================="

# If arguments are passed, act as a docker compose wrapper (like up.sh)
if [ "$#" -gt 0 ]; then
    log "Custom command detected: $COMPOSE $*"
    $COMPOSE "$@"
    exit 0
fi

# --- Step 1: Check what changed ---
CHANGED_FILES=$(git diff --name-only HEAD@{1} HEAD 2>/dev/null || true)
CADDY_CHANGE=$(printf '%s\n' "$CHANGED_FILES" | grep -E "^Caddyfile$" || true)
# Scripts are executed from the checkout, not baked into images. Treating a
# deploy-script edit as an infrastructure change made a UI-only release pull
# every image on a slow link, so scripts deliberately do not trigger that.
INFRA_CHANGE=$(printf '%s\n' "$CHANGED_FILES" | grep -E "^docker-compose|^Dockerfile" || true)

# Identify specific services that changed
MODIFIED_SERVICES=""
SHARED_FILE_CHANGE=false
if [ -n "$CHANGED_FILES" ]; then
    # Check for shared files that affect all services
    if printf '%s\n' "$CHANGED_FILES" | grep -qE "^services/config\.py$"; then
        SHARED_FILE_CHANGE=true
    fi
    # Extract service names from paths like services/gateway/...
    # Only match known service directories. bible was missing from this list,
    # so a change to it was reported as "no service changes detected" and never
    # deployed by this script.
    KNOWN_SERVICES="automation|bible|control_plane|dns|execution|frames|gateway|geo|identity|logging|rag|storage|telemetry|ui|workspace_runtime"
    MODIFIED_SERVICES=$(printf '%s\n' "$CHANGED_FILES" | grep "^services/" | cut -d'/' -f2 | grep -E "^(${KNOWN_SERVICES})$" | sort | uniq || true)
fi

log "Changes detected in: $CHANGED_FILES"

# --- Step 2: Pull and Restart ---
if [ -n "$INFRA_CHANGE" ]; then
    log "Infrastructure changes detected; pulling all images."
    log "Running: $COMPOSE pull && $COMPOSE up -d"
    $COMPOSE pull 2>&1 | tee -a "$LOG_FILE"
    $COMPOSE up -d 2>&1 | tee -a "$LOG_FILE"
elif [ "$SHARED_FILE_CHANGE" = true ]; then
    log "Shared config change detected; pulling all images."
    log "Running: $COMPOSE pull && $COMPOSE up -d"
    $COMPOSE pull 2>&1 | tee -a "$LOG_FILE"
    $COMPOSE up -d 2>&1 | tee -a "$LOG_FILE"
elif [ -n "$MODIFIED_SERVICES" ]; then
    log "Service changes detected: $MODIFIED_SERVICES"
    # The changed services only, and one at a time. Pulling everything was
    # justified as "base image changes affect all services", but that is the
    # case handled above; when only services moved, each one's image is the
    # only thing that changed. The pulls are serial because this host's link
    # to the registry fails layers when two pulls share it -- a parallel pull
    # here once spent an hour restarting the same layers and ended in
    # "unexpected EOF" without delivering anything.
    for SVC in $MODIFIED_SERVICES; do
        log "Pulling: $SVC"
        $COMPOSE pull "$SVC" 2>&1 | tee -a "$LOG_FILE"
    done
    for SVC in $MODIFIED_SERVICES; do
        log "Restarting: $SVC"
        $COMPOSE up -d "$SVC" 2>&1 | tee -a "$LOG_FILE"
    done
else
    log "No service or infra changes detected."
fi

if [ -n "$CADDY_CHANGE" ]; then
    log "Caddy configuration change detected; restarting caddy."
    $COMPOSE restart caddy 2>&1 | tee -a "$LOG_FILE"
fi

# Safeguard: if a concurrent compose run or dependency race left any sharedllm_*
# container stuck in "created" state (like sharedllm_telemetry on 2026-12-17),
# start it immediately because restart: unless-stopped never starts a container
# that has never been started once.
STUCK_CREATED=$(docker ps -a --filter 'name=^sharedllm_' --filter 'status=created' --format '{{.Names}}' || true)
if [ -n "$STUCK_CREATED" ]; then
    log "WARNING: Starting sharedllm containers left in Created state: $STUCK_CREATED"
    for CTR in $STUCK_CREATED; do
        docker start "$CTR" 2>&1 | tee -a "$LOG_FILE" || true
    done
fi

log "Waiting 15s for SOA stack to initialize..."
sleep 15

# --- Step 3: Verify the API is healthy inside the Docker boundary ---
# Using docker exec ensures we hit the container internally, avoiding port blockages.
HEALTH_URL="http://127.0.0.1:11435/health/ready"
log "Checking SOA Readiness at $HEALTH_URL via Docker internal network..."

MAX_ATTEMPTS=12
ATTEMPT=0
HEALTHY=false

while [ $ATTEMPT -lt $MAX_ATTEMPTS ]; do
    ATTEMPT=$((ATTEMPT + 1))
    
    # Execute the curl command INSIDE the gateway container
    HTTP_CODE=$($COMPOSE exec -T gateway curl -s -o /dev/null -w "%{http_code}" "$HEALTH_URL" 2>/dev/null || echo "000")
    
    if [ "$HTTP_CODE" = "200" ]; then
        HEALTHY=true
        log "API healthy (HTTP $HTTP_CODE) after attempt $ATTEMPT."
        DEGRADED_SVCS=$($COMPOSE exec -T gateway curl -s "$HEALTH_URL" 2>/dev/null | python3 -c "import sys,json; d=json.load(sys.stdin); bad=[k+':'+str(v) for k,v in (d.get('services') or {}).items() if v!='OK']; print(', '.join(bad))" 2>/dev/null || true)
        if [ -n "$DEGRADED_SVCS" ]; then
            log "WARNING: /health/ready reported DEGRADED services: $DEGRADED_SVCS"
        fi
        break
    fi
    log "Attempt $ATTEMPT/$MAX_ATTEMPTS: API not ready yet (HTTP $HTTP_CODE). Retrying in 5s..."
    sleep 5
done

if [ "$HEALTHY" = false ]; then
    log "ERROR: API did not become healthy after $MAX_ATTEMPTS attempts. Check logs."
    log "Run: docker compose logs --tail 50 gateway"
    exit 1
fi

# --- Step 4: Stage the OTA web bundle for the mobile app ---
# Without this the native app keeps loading the bundle from the last manual
# deploy, so a UI release can be live on the web and still invisible on phones.
UI_CONTAINER=$(docker ps --filter 'name=sharedllm_ui' --format '{{.Names}}' | head -1)
if [ -n "$UI_CONTAINER" ]; then
    log "Staging OTA update bundle from $UI_CONTAINER..."
    mkdir -p "$REPO_DIR/data/app_updates"
    if ! docker cp "$UI_CONTAINER:/usr/share/nginx/html/bundle.zip" "$REPO_DIR/data/app_updates/bundle.zip"; then
        log "ERROR: Could not copy bundle.zip out of $UI_CONTAINER; refusing to publish stale OTA metadata."
        exit 1
    fi
    if ! docker cp "$UI_CONTAINER:/usr/share/nginx/html/version.json" "$REPO_DIR/data/app_updates/.bundle_version.json"; then
        log "ERROR: Could not copy version.json out of $UI_CONTAINER."
        exit 1
    fi

    BUNDLE_SHA=$(python3 -c "import json;print(json.load(open('$REPO_DIR/data/app_updates/.bundle_version.json')).get('git_sha') or json.load(open('$REPO_DIR/data/app_updates/.bundle_version.json')).get('gitSha') or 'unknown')")
    BUNDLE_VERSION=$(python3 -c "import json;print(json.load(open('$REPO_DIR/data/app_updates/.bundle_version.json')).get('version') or '0.0.0')")
    if [ "$BUNDLE_SHA" = "unknown" ] || [ -z "$BUNDLE_SHA" ]; then
        log "ERROR: Built UI bundle has no git_sha; refusing to publish an unidentifiable bundle."
        exit 1
    fi

    BUILD_TIME=$(date -u +%Y-%m-%dT%H:%M:%SZ)
    cat << JSON_EOF > "$REPO_DIR/data/app_updates/version.json"
{
  "version": "$BUNDLE_VERSION",
  "git_sha": "$BUNDLE_SHA",
  "build_timestamp": "$BUILD_TIME",
  "release_notes": "Jarvis OS Over-The-Air Update"
}
JSON_EOF
    rm -f "$REPO_DIR/data/app_updates/.bundle_version.json"
    log "Published OTA bundle $BUNDLE_SHA (version $BUNDLE_VERSION)."
else
    log "WARNING: UI container not found; OTA bundle was not updated."
fi

# --- Step 5: Force-reseed Identity (prompts + models from .md/.env) ---
log "Force-reseeding Identity service (prompts + models)..."
$COMPOSE exec -T identity curl -s -X POST "http://127.0.0.1:8001/api/admin/seed?force=true" \
     -H "X-Internal-Secret: $INTERNAL_SECRET" \
     | tee -a "$LOG_FILE"

# --- Step 5: Re-ingest HA devices ---
log "Re-ingesting Home Assistant devices via Gateway..."
# Execute the POST request INSIDE the gateway container. It runs as the
# household, which the gateway grants only to a caller holding the internal
# secret; without it this step was refused (401) on every deploy.
$COMPOSE exec -T gateway curl -s -X POST "http://127.0.0.1:11435/api/discovery/sync" \
     -H "Content-Type: application/json" \
     -H "X-Internal-Secret: $INTERNAL_SECRET" \
     -d '{}' \
     | tee -a "$LOG_FILE"

log "========================================="
log "Deploy complete."
log "========================================="
