#!/usr/bin/env bash
# refresh_map_data.sh
# Usage: scripts/refresh_map_data.sh [--regions FILE] [--search-only|--roads-only]
#        scripts/refresh_map_data.sh --install   schedule it monthly in this user's crontab
#
# Keeps the address search (Nominatim) and the road network (OSRM) on the
# states in osrm/regions.txt, the one list both use, and on current data.
#
# Search: each region's latest Geofabrik extract is downloaded inside the
# nominatim container and merged into its database with `nominatim add-data`,
# which adds new places and updates changed ones while search keeps answering.
# (A place deleted from OpenStreetMap stays until the next full import.) It is
# niced and limited to two threads; the container's own memory cap applies.
#
# Roads: the "Build OSRM map" workflow rebuilds the OSRM images from the same
# list on the 1st of each month; this pulls them and restarts osrm and
# osrm-foot, which takes a few seconds.
#
# Runs on the server, from the checkout, by hand or from cron (--install puts
# it at 03:30 on the 2nd, after the workflow). Admins are told how it ended
# (scripts/notify_admins.sh, tag admin:mapdata). Output goes to
# data/map_refresh.log when run from cron.

set -uo pipefail
export PATH="${PATH:-}:/usr/local/bin:/usr/bin:/bin"
cd "$(dirname "$0")/.." || exit 1
ROOT=$(pwd)
REGIONS="$ROOT/osrm/regions.txt"
DO_SEARCH=1
DO_ROADS=1

while [ $# -gt 0 ]; do
    case "$1" in
        --install)
            line="30 3 2 * * $ROOT/scripts/refresh_map_data.sh >> $ROOT/data/map_refresh.log 2>&1"
            { crontab -l 2>/dev/null | grep -vF "scripts/refresh_map_data.sh"; echo "$line"; } | crontab - || exit 1
            echo "[OK] map data: monthly refresh scheduled (03:30 on the 2nd, server time)"
            exit 0 ;;
        --regions) REGIONS="$2"; shift ;;
        --search-only) DO_ROADS=0 ;;
        --roads-only) DO_SEARCH=0 ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

echo "=== $(date -Is) map data refresh"
mapfile -t URLS < <(grep -vE '^\s*(#|$)' "$REGIONS" | grep -E '^https://download\.geofabrik\.de/.+\.osm\.pbf$')
if [ "${#URLS[@]}" -eq 0 ]; then
    echo "[FAIL] map data: no regions in $REGIONS"
    exit 1
fi

failed=()
loaded=()

if [ "$DO_SEARCH" = 1 ]; then
    N=sharedllm_nominatim
    # Each state is loaded in chunks, one add-data run per chunk: a single
    # run over a whole state was OOM killed every time (see
    # scripts/split_osm_pbf.py). add-data only loads; "nominatim index"
    # afterwards is what makes the new places searchable.
    docker cp scripts/split_osm_pbf.py "$N":/tmp/split_osm_pbf.py
    for url in "${URLS[@]}"; do
        name=$(basename "$url" -latest.osm.pbf)
        file="/tmp/refresh-$name.osm.pbf"
        echo "--- search: $name"
        ok=0
        # shellcheck disable=SC2016
        if docker exec "$N" curl -fsSL --retry 5 --retry-delay 30 --retry-all-errors -o "$file" "$url" \
            && docker exec "$N" chown nominatim:nominatim "$file" \
            && chunks=$(docker exec -u nominatim "$N" python3 /tmp/split_osm_pbf.py "$file" "/tmp/chunk-$name"); then
            ok=1
            for chunk in $chunks; do
                if ! docker exec "$N" sh -c 'cd "$PROJECT_DIR" && sudo -E -u nominatim nice -n 10 \
                       nominatim add-data --file "$1" --threads 2 --osm2pgsql-cache 300' _ "$chunk"; then
                    ok=0
                    break
                fi
            done
        fi
        if [ "$ok" = 1 ]; then
            loaded+=("$name")
        else
            failed+=("search:$name")
        fi
        docker exec "$N" sh -c 'rm -f "$1" /tmp/chunk-"$2"-*.osm.pbf' _ "$file" "$name"
    done
    if [ "${#loaded[@]}" -gt 0 ]; then
        echo "--- search: indexing"
        # shellcheck disable=SC2016
        if ! docker exec "$N" sh -c 'cd "$PROJECT_DIR" && sudo -E -u nominatim nice -n 10 nominatim index --threads 2'; then
            failed+=("search:index")
        fi
    fi
fi

if [ "$DO_ROADS" = 1 ]; then
    echo "--- roads: pulling the OSRM images built from the same list"
    if docker compose pull -q osrm osrm-foot && docker compose up -d osrm osrm-foot; then
        loaded+=("roads")
    else
        failed+=("roads")
    fi
fi

summary="Loaded: ${loaded[*]:-nothing}"
if [ "${#failed[@]}" -gt 0 ]; then
    echo "[FAIL] map data: ${failed[*]} ($summary)"
    scripts/notify_admins.sh "Map data refresh failed" "Failed: ${failed[*]}. $summary. See data/map_refresh.log." 4 admin:mapdata || true
    exit 1
fi
echo "[OK] map data: $summary"
scripts/notify_admins.sh "Map data refreshed" "$summary." 2 admin:mapdata || true
