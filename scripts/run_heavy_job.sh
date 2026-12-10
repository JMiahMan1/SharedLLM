#!/bin/bash
# run_heavy_job.sh - run a CPU/disk-heavy Docker job next to Jarvis without
# letting it starve the services.
#
# Usage:
#   ./scripts/run_heavy_job.sh --name tilemaker-na [options] -- \
#       docker run --rm -w /data -v /path:/data IMAGE [args...]
#
# The command after -- must start with "docker run". The script re-runs it
# with its own limits and a stable name (sharedllm-job-<name>):
#   --cpus <n>            hard CPU cap                (default 2)
#   --memory <size>       hard memory cap             (default 4g; includes
#                         page cache, so the job cannot push the services
#                         into swap)
#   --swap <size>         memory+swap cap             (default same as
#                         --memory: the job gets no swap)
#   --cpu-shares <n>      CPU weight under contention (default 128; services
#                         keep 1024, eight times the job)
#   --blkio-weight <n>    disk weight 10-1000         (default 100; services
#                         keep 500)
#   --detach              start in the background (no watchdog; caps still
#                         apply). Follow with docker logs -f <container>.
#   --no-watch            foreground, without the readiness watchdog.
#   --force               skip the preflight checks.
#   --name <name>         required; lowercase letters, digits, - and _.
#
# Preflight (skipped with --force) refuses to start unless:
#   - the gateway's /health/ready says READY
#   - MemAvailable covers --memory plus a 1 GiB reserve
#   - the 1-minute load is below twice the CPU count
#
# Foreground mode (default) runs a watchdog: when the gateway stops reporting
# READY twice in a row it pauses the job (docker pause), and resumes it once
# READY returns. The job therefore yields even if a limit is mis-sized.
#
# Stop:  docker stop sharedllm-job-<name>   (or Ctrl-C in foreground)
# Logs:  docker logs -f sharedllm-job-<name>
#
set -euo pipefail

CPUS=2
MEMORY=4g
SWAP=""
IO_WEIGHT=100
CPU_SHARES=128
DETACH=0
WATCH=1
FORCE=0
NAME=""
GATEWAY_URL="${GATEWAY_URL:-http://127.0.0.1:11435}"

usage() {
    sed -n '2,38p' "$0" | sed 's/^# \{0,1\}//'
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --name)        NAME="${2:?--name needs a value}"; shift 2 ;;
        --cpus)        CPUS="${2:?--cpus needs a value}"; shift 2 ;;
        --memory)      MEMORY="${2:?--memory needs a value}"; shift 2 ;;
        --swap)        SWAP="${2:?--swap needs a value}"; shift 2 ;;
        --io-weight)   IO_WEIGHT="${2:?--io-weight needs a value}"; shift 2 ;;
        --cpu-shares)  CPU_SHARES="${2:?--cpu-shares needs a value}"; shift 2 ;;
        --detach|-d)   DETACH=1; shift ;;
        --no-watch)    WATCH=0; shift ;;
        --force)       FORCE=1; shift ;;
        -h|--help)     usage; exit 0 ;;
        --)            shift; break ;;
        *)             echo "[job] unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
done

if [ -z "$NAME" ]; then
    echo "[job] --name is required" >&2
    usage >&2
    exit 2
fi
if [[ ! "$NAME" =~ ^[a-z0-9][a-z0-9_-]{0,39}$ ]]; then
    echo "[job] --name must be 1-40 chars: lowercase letters, digits, - or _" >&2
    exit 2
fi
if [ "$#" -lt 2 ] || [ "$1" != "docker" ] || [ "$2" != "run" ]; then
    echo "[job] the command after -- must start with: docker run" >&2
    exit 2
fi
shift 2
EXTRA=("$@")

# The runner owns these flags; a second copy would make docker fail or defeat
# the limits it is enforcing.
for arg in "${EXTRA[@]}"; do
    case "$arg" in
        --name|--name=*|--cpus|--cpus=*|--memory|--memory=*|--memory-swap|--memory-swap=*|\
        --cpu-shares|--cpu-shares=*|--blkio-weight|--blkio-weight=*|-d|--detach)
            echo "[job] '$arg' is managed by run_heavy_job.sh; remove it from the docker run command" >&2
            exit 2 ;;
    esac
done

CONTAINER="sharedllm-job-$NAME"

size_to_kb() {
    local s="$1" num unit
    if [[ "$s" =~ ^([0-9]+)([kKmMgGtT]?)$ ]]; then
        num="${BASH_REMATCH[1]}"
        unit=$(printf '%s' "${BASH_REMATCH[2]}" | tr 'A-Z' 'a-z')
    else
        echo "[job] invalid size: $s" >&2
        exit 2
    fi
    case "$unit" in
        k) echo $((num)) ;;
        m) echo $((num * 1024)) ;;
        g) echo $((num * 1024 * 1024)) ;;
        t) echo $((num * 1024 * 1024 * 1024)) ;;
        "") echo $((num / 1024)) ;;
    esac
}

preflight() {
    local ncpu avail_kb need_kb load1 ready
    ncpu=$(nproc)
    avail_kb=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
    need_kb=$(( $(size_to_kb "$MEMORY") + 1024 * 1024 ))
    if [ "$avail_kb" -lt "$need_kb" ]; then
        echo "[job] NOT starting: ${avail_kb} kB available, need ${need_kb} kB" \
             "(--memory ${MEMORY} plus a 1 GiB reserve)" >&2
        echo "[job] free memory or run with --force if you accept the risk" >&2
        return 1
    fi
    load1=$(cut -d' ' -f1 /proc/loadavg)
    if awk -v l="$load1" -v n="$ncpu" 'BEGIN { exit !(l > 2 * n) }'; then
        echo "[job] NOT starting: 1-minute load ${load1} is above 2x ${ncpu} CPUs" >&2
        echo "[job] wait for the host to settle (or use --force)" >&2
        return 1
    fi
    if ! command -v curl >/dev/null 2>&1; then
        echo "[job] NOT starting: curl is needed for the gateway readiness check" >&2
        return 1
    fi
    ready=$(curl -fsS -m 5 "$GATEWAY_URL/health/ready" 2>/dev/null || true)
    case "$ready" in
        *'"status":"READY"'*) : ;;
        *)
            echo "[job] NOT starting: gateway is not READY at $GATEWAY_URL/health/ready" >&2
            echo "[job] fix the services first, then retry" >&2
            return 1 ;;
    esac
    echo "[job] preflight OK: ${avail_kb} kB available, load ${load1}, gateway READY"
}

watchdog() {
    local fails=0 state
    while kill -0 "$JOB_PID" 2>/dev/null; do
        sleep 20 || break
        kill -0 "$JOB_PID" 2>/dev/null || break
        state=$(docker inspect -f '{{.State.Status}}' "$CONTAINER" 2>/dev/null || echo missing)
        case "$state" in
            running|paused) : ;;
            *) break ;;
        esac
        if curl -fsS -m 5 "$GATEWAY_URL/health/ready" 2>/dev/null | grep -q '"status":"READY"'; then
            fails=0
            if [ "$state" = "paused" ]; then
                if docker unpause "$CONTAINER" >/dev/null 2>&1; then
                    echo "[job] gateway READY again; resumed $CONTAINER"
                fi
            fi
        else
            fails=$((fails + 1))
            if [ "$fails" -ge 2 ] && [ "$state" = "running" ]; then
                if docker pause "$CONTAINER" >/dev/null 2>&1; then
                    echo "[job] gateway is not READY; paused $CONTAINER (resumes when READY)"
                fi
            fi
        fi
    done
}

cleanup() {
    trap - EXIT INT TERM HUP
    if [ -n "${WATCH_PID:-}" ]; then
        kill "$WATCH_PID" 2>/dev/null || true
    fi
    docker unpause "$CONTAINER" >/dev/null 2>&1 || true
    docker stop -t 20 "$CONTAINER" >/dev/null 2>&1 || true
    docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
}

if docker inspect "$CONTAINER" >/dev/null 2>&1; then
    echo "[job] container $CONTAINER already exists; stop/remove it first" >&2
    exit 2
fi

trap cleanup EXIT INT TERM HUP

echo "[job] $CONTAINER: cpus=$CPUS memory=$MEMORY swap=${SWAP:-$MEMORY}" \
     "cpu-shares=$CPU_SHARES io-weight=$IO_WEIGHT"

if [ "$FORCE" -eq 1 ]; then
    echo "[job] preflight skipped (--force)"
else
    preflight || exit 1
fi

DOCKER_FLAGS=(
    --name "$CONTAINER"
    --cpus "$CPUS"
    --cpu-shares "$CPU_SHARES"
    --memory "$MEMORY"
    --memory-swap "${SWAP:-$MEMORY}"
    --blkio-weight "$IO_WEIGHT"
)

if [ "$DETACH" -eq 1 ]; then
    docker run -d "${DOCKER_FLAGS[@]}" "${EXTRA[@]}"
    echo "[job] started detached: $CONTAINER"
    echo "[job] follow: docker logs -f $CONTAINER"
    echo "[job] stop:   docker stop $CONTAINER"
    echo "[job] note: detached mode has no readiness watchdog; the caps still apply" >&2
    exit 0
fi

set +e
docker run "${DOCKER_FLAGS[@]}" "${EXTRA[@]}" &
JOB_PID=$!
set -e

if [ "$WATCH" -eq 1 ]; then
    watchdog &
    WATCH_PID=$!
    echo "[job] watchdog on: pauses the job if the gateway stops reporting READY"
fi

set +e
wait "$JOB_PID"
rc=$?
set -e

if [ -n "${WATCH_PID:-}" ]; then
    kill "$WATCH_PID" 2>/dev/null || true
    WATCH_PID=""
fi

oom=$(docker inspect -f '{{.State.OOMKilled}}' "$CONTAINER" 2>/dev/null || true)
if [ "$oom" = "true" ]; then
    echo "[job] container was OOM-killed by its --memory cap" >&2
fi

case "$rc" in
    0)   echo "[job] $CONTAINER finished" ;;
    137) echo "[job] $CONTAINER was killed (137): raise --memory, reduce the job, or use a bigger host" >&2 ;;
    *)   echo "[job] $CONTAINER failed with exit code $rc" >&2 ;;
esac

trap - EXIT INT TERM HUP
cleanup
exit "$rc"
