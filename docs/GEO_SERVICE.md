# Geo Service

**Port:** 8009 · **Image:** `ghcr.io/jmiahman1/sharedllm-geo:latest` · **Code:** `services/geo/`

Life360-style family location and activity layer: live positions, places,
trips, steps, workouts, achievements and stars. Self-hosted, nothing sent to
Google.

## Data sources

- **Home hub** (Home Assistant or HomeHub, whichever is configured —
  `_hub_kind()` in `services/geo/main.py` answers `home_assistant` or
  `homehub`; the hub token is the household HA token while one is set,
  otherwise the hub's own login, which only ever goes to `HOMEHUB_URL`):
  `person` / `device_tracker` states, Recorder history for replay,
  `device_tracker.see` for pushes. Called with the insecure pooled client
  (HA uses a self-signed cert). Places/zones do **not** come from here —
  every place is a HomeHub zone (see "Places" below).
- **The Jarvis app**: phones post GPS to `POST /api/users/{user}/location`
  (gateway → Identity), which stores `user_location:{user}` and forwards to
  HA and to geo (`/people/{id}/record`). The Android app's native
  `LocationTrackingService` keeps posting with the app closed when the user
  allowed "Allow all the time" (see `docs/FAMILY_HUB.md`).
- **OSRM** (`osrm` roads, `osrm-foot` paths) for map matching and ETAs, and
  **Nominatim** for place names, both self-hosted (below). With `OSRM_URL`
  unset or OSRM down, map matching returns nothing and raw fixes are used.

## Endpoints (`services/geo/main.py`; gateway proxies under `/api/geo/*`)

| Area | Routes |
|---|---|
| Health / client | `GET /health`, `GET /` (static map client) |
| People and places | `GET /people`, `GET /zones`, `GET /people/{id}/history`, `POST /people/{id}/see` (internal secret), `POST /people/{id}/record`, `GET /closest`, `GET /people/{id}/eta`, `GET /people/{id}/telemetry`, `GET /telemetry/{id}`, `GET /android_auto` |
| Places | Geo stores no places. Every place is a HomeHub zone (Home, the zones drawn on Devices > Rooms & places or imported from Home Assistant, and the places people save in Wander), read from HomeHub's `GET /hub/zones?all=1` with the internal secret (`services/geo/hub_places.py`) and cached for 5 minutes. `GET /zones?viewer=` answers them as GeoJSON (the family's places plus the viewer's own private ones; `important`, `notify`, `icon`, `owner`, `scope`, `custom` for a place saved in Wander); `POST /zones/refresh` reads them again now (the gateway calls it after a change). With no HomeHub set up there are no places: `/zones` answers `hub_zones: "unavailable"` and an empty list, and nothing falls back to another store |
| Changing places | Through the gateway, which writes HomeHub: `PUT /api/geo/places/{zone_id}` `{important, notify, icon?}` (admins only; marks a place important and picks who hears), and `/api/geo/saved-places` (anyone adds their own, shared with the family or private; the owner or an admin changes or removes one; nobody, an admin included, sees someone else's private place). Admins also draw zones and move Home on Devices > Rooms & places (`/api/homehub/zones`, `/api/homehub/zones/home`) |
| Moving places in (once) | At start geo moves what it used to keep (`geo:places`, and `geo:place_settings` for important/notify/icon per zone) into HomeHub with `POST /hub/zones/import`: ids are kept, a family place keeps the `zone.*` entity the old mirror gave it, and presence state and reminders that named `place.<id>` follow it. Idempotent, logged with counts, marked done in `geo:places_moved_to_homehub`, retried every 5 minutes while HomeHub cannot take it. Geo's old keys are left as they were, a backup until a later cleanup |
| Visit suggestions | `GET /visit-suggestions?user=`, `POST /visit-suggestions/dismiss` `{lat, lon}` (gateway `/api/geo/visit-suggestions`, always the caller). A spot someone has stayed 30+ minutes at on two or more occasions, so Wander can offer to save it as a place |
| Place search | `GET /search?q=&lat=&lon=&limit=` (gateway `/api/geo/search`, signed-in callers). Addresses, businesses and places for the maps' search box, from the household Nominatim only, nearest `lat`/`lon` first; `available: false` when that Nominatim is down. Covers the regions in `osrm/regions.txt` |
| Route | `GET /route?from=lat,lon&to=lat,lon&mode=driving\|walking` (gateway `/api/geo/route`, signed-in callers). The route's line (GeoJSON `[lon, lat]`), up to two alternatives and turn-by-turn steps as sentences, from the household OSRM (`directions.py`). `problem` is `outside_map`, `no_route` or `unavailable` when there is none |
| Place reminders | `GET /place-reminders?user=`, `POST /place-reminders?user=` `{zone, on: arrive\|leave, title, url?}`, `DELETE /place-reminders/{id}?user=` (internal secret; gateway `/api/geo/place-reminders`, always the caller). A note's "when I get home" reminder, rung once by that person's own arrival or departure (docs/NOTES.md) |
| Trips | `GET /trips`, `GET/PATCH /trips/{id}`, `PATCH /trips/{id}/share`, `GET /trips/{id}/route`, `GET /trips/{id}/locations`, `GET /locations/suggestions` |
| Steps and metrics | `POST/GET /steps`, `GET /steps/sources`, `GET /steps/ranges`, `GET/PUT /steps/goal`, `GET /metrics/ranges`, `GET /metrics/catalog`, `GET /events` |
| Workouts | `GET /workouts`, `POST /workouts/start`, `GET /workouts/active`, `POST /workouts/stop`, `GET /workouts/{id}/route`, `POST /workouts/import` (gateway `/api/geo/workouts/import`; workouts the caller's phone read from Health Connect, for the caller only) |
| Person watches | `GET/POST /person-watches`, `DELETE /person-watches/{watch_id}` (gateway `/api/geo/person-watches`). A one-shot watch on one person; expires the day after it is set (`geo/person_watches.py`) |
| Proximity | `GET /proximity/near`, `GET /proximity/config`, `POST /proximity/key/rotate`, `POST /proximity/{user}` (gateway `/api/geo/proximity*`). BLE "travelling together" bands — next to you / same room / nearby, never metres (`geo/proximity.py`; guardian UI `NearbyChildCard.tsx`) |
| Meetup and driving | `GET /meetup`, `POST /driving-events`, `GET /people/{user}/driving`, `GET /people/{user}/heading`, `GET /people/{user}/day`, `GET /city-name`, `GET /places/nearby` |
| Goals, achievements, stars | `GET/PUT /goals`, `GET /achievements`, `GET /points`, `GET/POST /api/geo/stars` (`docs/ACHIEVEMENTS.md`) |
| Sharing | `GET /activity/summary`, `GET /activity/feed` (consent-gated) |
| Trends | `GET /trends/activity` (read-only), `POST /trends/activity/analyze` (explicit opt-in, per-user lock) |
| Vehicles | `GET/POST /vehicles`, `DELETE /vehicles/{id}`, `GET /vehicles/assigned/{user}`, `POST /vehicles/assign`, `GET /vehicle-lookup/*`, `GET /fuel-prices` |
| Maps | `GET /map/regions` |

## Notices

All through `services/common/notify.py` (docs/PUSH.md), to the family members
who may see the person (sharing consent), never to the person themselves.

- **Arrivals and departures** (`_notify_presence`): entering or leaving an HA
  zone is batched per `(zone, kind)` window (`PRESENCE_GROUP_WINDOW_S`,
  default 90 seconds) and flushed as one grouped `family_presence` notice per
  eligible viewer (tag `presence:{zone_id}:{kind}:{window_id}`, Map button to
  `/wander?person=<first visible person>`). A departure from anywhere but home
  carries the drive time home when the visible members share one ETA. Whether
  someone wants them is their `family_presence` preference, applied by telemetry.
  Geo's own per-person switch (`GET/PUT /presence-alerts`) is gone; the notice
  sweep moved anyone who had it off to `family_presence=false` once.
- **Important places**: a place marked important (kept with the place on
  HomeHub, `important` and `notify`) makes its arrivals and
  departures `family_safety` notices (priority 4, tag `place:<user>`) for the
  people chosen for it, or everyone who may see the person when none are
  chosen. Everyone else still gets the ordinary `family_presence` notice.
- **Private places**: a place someone keeps private (`visibility: private` on
  HomeHub, known to geo as `place.<id>`) counts only for that person's own
  arrivals, departures, reminders, long stops and visit suggestions. It never
  names a spot anyone else sees (a day's stops, a trip's ends, `/place-name`,
  `/people`), and HomeHub never publishes it as a `zone.*` state.
- **Place reminders** (`services/geo/place_reminders.py`): the same
  transitions ring the person's own "when I get home" reminders, a `timers`
  notice to them alone, once; then the reminder is removed.
- **Long stops**: every breadcrumb moves the person's stop (`geo:stop:<user>`;
  within `LONG_STOP_RADIUS_M`, 150 m, it is the same stop). A stop of
  `LONG_STOP_HOURS` (2) somewhere that is not a zone is one `family_safety`
  notice naming the place (Nominatim), once per stop, only during
  `LONG_STOP_ACTIVE_HOURS` local (`8-21`; `0-24` for any hour). A stop with no
  fix for 6 h is a phone that went quiet and is left alone.
- **Steps**: the daily goal and the Sunday summary, see HEALTH_STEPS.md.

## Trips: how a drive is recorded

Every fix that reaches `record_point` (accuracy ≤ 100 m, not an impossible
jump checked against OSRM) goes through `process_trip_point`:

- **Start / advance** at ≥ 10 mph. Speed is the fix's own, else derived from
  the previous breadcrumb **only when the two are ≤ 120 s apart**.
- **Finish** after 15 min without moving (`TRIP_IDLE_S`). A background
  sweeper (`_idle_trip_sweeper`, every 60 s) finishes idle drives on the
  server's clock; reads of `/trips` do too. The longer idle window keeps a
  traffic light, a school pickup or a phone in Doze from splitting one drive
  into several. While a trip is active, low-speed fixes extend its
  breadcrumb trail and destination without extending its driving time.
- On finish the trail is map-matched (OSRM): road distance wins; a trail that
  fits no road, or matches below the confidence floor, is discarded as a
  phantom; anything under 0.2 mi is dropped. A trip with no moving time is
  never stored, and older zero-duration records plus short records wholly
  inside a longer drive are hidden from `/trips`.

So trip detection needs a phone that reports every ~30 s while moving. A
phone that only sends its 5-10 minute heartbeat (no "Allow all the time",
battery optimisation on, or an OEM that kills the service) never produces a
trip: its fixes are stored, but no two are close enough in time to measure a
speed. Seen live 2026-10-15: Sam's phone reported every ~600 s for days,
so none of the 15 trips were hers.

`GET /trips?scope=family&viewer=…` is what Wander shows: the viewer's trips
plus those of everyone who shares their activity with them
(`_viewer_may_see`, one sharing lookup per request), newest first, with
shared rides paired across people (`group_shared_trips` only pairs trips in
the same list). `user_id=…` returns one person's (consent-gated); the
`all` bucket is admin-only.

Trip start/end locations store `{name, latitude, longitude, address?}`.
Coordinates and distance are locked GPS telemetry, but `PATCH /trips/{id}`
accepts `start_name` / `end_name` / `start_address` / `end_address`, so a user
can rename a pin (or pick a nearby store/zone from `/locations/suggestions`).
User-picked names win on read (`source: "stored"`).

## Fuel prices

Each vehicle can store a `fuel_price_location` (ZIP code or city) when it is
created. Once a day geo's `_fuel_price_sweeper` asks AAA for that place's
prices (home zone when no ZIP was saved) and updates the vehicle's
`cost_per_gallon`: diesel vehicles use the diesel average, gasoline and
hybrid use regular, and electric vehicles are left alone. A failed lookup
keeps the previous price rather than guessing. The sweep is checked hourly
but runs once per local date; `POST /fuel-prices/refresh` forces it
service-to-service. New trips snapshot the refreshed price, so past trip
costs do not change when gas moves.

## Configuration

| Setting | Source | What |
|---|---|---|
| `HA_URL`, `HA_TOKEN` | Identity | Home Assistant (hub token while one is set) |
| `HOMEHUB_URL` | compose env | HomeHub base URL; required for places (`hub_places.py` raises `PlacesUnavailable` without it) |
| `OSRM_URL`, `OSRM_FOOT_URL` | compose env | road / foot routing |
| `NOMINATIM_URL` | compose env | self-hosted geocoding (public Nominatim is the fallback outside the import) |
| `FAMILY_CHAT_TOKEN` | env | room for achievement cards (silent when unset) |
| `APP_TIMEZONE` | env | day boundaries (your zone, e.g. `America/Denver`; defaults to `TZ`; geo refuses to start with neither set) |
| `LONG_STOP_HOURS`, `LONG_STOP_RADIUS_M`, `LONG_STOP_ACTIVE_HOURS` | env | long stop notices (2 h, 150 m, `8-21`) |
| `WEEKLY_SUMMARY_HOUR` | env | Sunday step summary from this local hour (19) |

Registered in `services/config.py` as `GEO_SVC_URL` (`BRIDGE_GEO_SVC_URL`),
routed via Caddy `:8009`.

## Maps on the server (live on 205 since 2026-10-07)

- `osrm` (roads, ~770 MB) and `osrm-foot` (paths, ~1.2 GB), both rebuilt by
  GitHub Actions from `osrm/regions.txt` (`.github/workflows/osrm-map.yml`);
  the control plane redeploys both after a build (`services/control_plane/osrm_map.py`).
- `nominatim` (one region, e.g. a US state; ~10 GB on disk in `data/nominatim`, ~1.5 GB RAM). It
  does not grow with `osrm/regions.txt`: places outside that region use the public
  service. Re-importing a merged extract would cover more.
- Leave-by reminders need the person's own events and a fresh position;
  phones without the battery exemption or "Allow all the time" go quiet.

## Clients

- **In-app** (React): MapLibre GL maps (`components/geo/LiveFamilyMap.tsx`,
  `MiniRouteMap.tsx`, `TripLocationsMap.tsx`, shared style in
  `lib/vectorMap.ts`; see `docs/MAP_GAPS.md`). Freshness: live < 2 min, recent
  < 15 min, last seen up to 24 h (dimmed pin); members within 60 m cluster;
  the map starts at the home zone and auto-fits once. The UI reads positions
  from `GET /api/users/location/all` (signed-in members only, as is
  `GET /api/users/{user}/location`) and ages a pin by when the fix was taken
  (`timestamp`), not when it arrived (`updated_at`): a phone re-sends a held
  fix when it gets no new one.
- **Wander cards** (`lib/familyCards.ts`) merge each HA `person` with the
  app's own fix, whichever is newer. Route thumbnails are one TanStack query
  per trip (`routeQueryKey`), shared with the Route Map modal.
- **Standalone**: a MapLibre page at `GET /` (`services/geo/static/index.html`,
  self-hosted North America PMTiles at `/tiles/north-america-latest.pmtiles`,
  no build step). The geo internal-secret middleware makes `/` service-to-service
  only; browsers use the Caddy-served public demo at `/tiles/`
  (`services/geo/static/vector.html`).

## Why the home hub and not Traccar

The household hub was already deployed and its companion app pushes
GPS/battery, so geo treats it as first-class: `_hub_kind()` answers
`home_assistant` or `homehub`, and `_hub_target()` prefers the household HA
token while one is configured and otherwise uses the hub's own login
(which never goes to `HA_URL`). Traccar (Apache-2) stays the documented
upgrade path if the hub's sharing/geofence model proves insufficient; HA has
a `traccar_server` integration, so clients would not need rework.

## License notes

MapLibre GL JS: BSD-2 · OSM data: ODbL · OSRM: BSD-2 ·
Nominatim: GPL-2 · HA core: Apache-2.
