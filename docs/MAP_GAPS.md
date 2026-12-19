# Map Study: Google Maps, MapQuest, and open-source map services, and the gaps to fill in Wander

Wander's map surface was compared with Google Maps, MapQuest, and the main open-source map services (Leaflet, MapLibre GL JS, OSRM, Valhalla, GraphHopper, Nominatim, Photon, Pelias, OsmAnd, Organic Maps, CoMaps, OpenMapTiles, PMTiles). The comparison is grounded in this repo: the Wander UI map components, the geo service endpoints, and the docs at `docs/GEO_SERVICE.md`.

## What Wander has today

Map rendering (all React maps and the standalone geo page use the self-hosted vector basemap; a public demo shares the tiles):

- `services/ui/src/components/geo/LiveFamilyMap.tsx`: MapLibre GL map on the self-hosted North America basemap served by Martin as XYZ vector tiles (`/map-tiles/north-america-latest/{z}/{x}/{y}` through Caddy), custom markers for family members and zones, clustering, freshness dimming (age from the fix timestamp), and a per-device light/dark/auto style preference (`services/ui/src/lib/mapStyle.ts`, `services/ui/src/components/settings/MapStylePanel.tsx`). The shared style and vector tile source live in `services/ui/src/lib/vectorMap.ts`.
- `services/ui/src/components/geo/MiniRouteMap.tsx`, `services/ui/src/components/geo/TripLocationsMap.tsx`, `services/ui/src/components/member/DayHistoryCard.tsx`: the same vector basemap, with MapLibre GeoJSON layers for trip and day-history paths. Small embedded maps use `cooperativeGestures`/`interactive: false` so they don't capture page scroll or taps on mobile.
- `services/geo/static/index.html` (standalone map): MapLibre GL JS (4.7.1, loaded from unpkg) with the self-hosted North America PMTiles, a people list and zones; no search. The geo service still requires its internal secret; Caddy injects it only for household-LAN clients on `:8009`, so the page works from a LAN browser while public-proxy traffic stays 403. The public demo at `/tiles/` (`services/geo/static/vector.html`) renders the same tiles with no household data.

Routing and ETAs (geo service, `services/geo/main.py`):

- `GET /eta`, `GET /people/{id}/eta`, and place-to-place `compute_place_eta` give a travel time to a destination (home, zone, saved place, address, or lat/lon) with mode `driving` or `walking`. The result has only `duration_s`, `distance_m`, and `eta` - no route geometry, no maneuver steps, no alternatives.
- `GET /route?from=&to=&mode=` (2026-12-11, `services/geo/directions.py`; gateway `/api/geo/route`) fills that gap: the full route line, up to two alternatives and turn-by-turn steps as sentences (P0-2 below).
- `map_match.route` (`services/geo/map_match.py`) likewise returns only `distance_m` and `duration_s`.
- `GET /closest` gives who can reach a place soonest (a table of durations).
- Trips are drives detected from fixes, map-matched to roads (OSRM). `GET /trips/{id}/route` returns the breadcrumb trace points (snapped to roads when matched) so the UI can draw the actual path; it is not a route geometry with steps.

Search and geocoding (geo service, server-side only):

- `_geocode_place` (Nominatim search, cached in Redis) resolves an address or place name when a destination is given as an address or name.
- Reverse geocoding (Nominatim) names positions (street/POI/city labels).
- `GET /locations/suggestions` for a coordinate returns the current place plus candidate labels: HA zones containing the point, POIs within about 250 m (the household Nominatim), and address components. This is used when editing trip locations, not as a search box.
- A search box exists on Wander's family map and in the new-place form (2026-12-11, `services/ui/src/components/geo/PlaceSearch.tsx`, over `GET /api/geo/search`; P0-1 below). Places are also created from admin-drawn zones (HomeHub) or manual lat/lon entry (`services/ui/src/components/wander/PlacesPanel.tsx`).

Places and alerts:

- Places are HomeHub zones plus saved places (manual lat/lon). Visit suggestions, place reminders, long stops, and geofence alerts from Home Assistant zones are implemented.

Already strong, not gaps: live clustering and freshness, day-history path maps, sharing consent, self-hosted OSRM and Nominatim for ETAs and geocoding.

## What the comparison solutions offer

Google Maps (Google Maps Platform and apps):

- Geocoding (forward, reverse, batch), search with suggestions, Directions (route geometry, turn-by-turn steps, alternatives, waypoints, travel modes, traffic-aware ETAs), Places (details, ratings, hours), Traffic, Street View, and Maps SDKs for web, Android, iOS, and Flutter.

MapQuest (platform):

- Geocoding (forward, reverse, batch), Routing and traffic, Search (place/address search, spatially aware suggestions with typo tolerance), Matrix, and maps.

Open-source services:

- Leaflet: lightweight raster tile client; plugins for clustering, drawing, geocoding; no vector tiles, no 3D.
- MapLibre GL JS: vector tiles (MVT/MLT), a JSON style spec with data-driven styling, rotation, pitch, and 3D terrain; PMTiles is a single-file archive of vector tiles readable in the browser (offline-capable where the data license allows).
- OSRM: high-performance routing (car, bike, foot), turn-by-turn, matrices, map matching; profiles are fixed at build time (Lua); no isochrones, no transit, no elevation.
- Valhalla: multi-modal routing (car, bike, pedestrian, transit), isochrones, matrices, map matching, elevation, optimized multi-stop routes, per-request costing (avoid tolls, ferries, prefer highways), time-dependent routing with traffic ingestion.
- GraphHopper: flexible profiles, isochrones, matrix, turn restrictions, GTFS transit, SRTM elevation; custom models at query time.
- Geocoders: Nominatim (structured, precise; weak on typo tolerance), Photon (search-as-you-type, typo tolerance, location bias, reverse geocoding; lighter), Pelias (multi-source: OSM, OpenAddresses, Who's On First, GeoNames; autocomplete).
- Offline navigation apps: OsmAnd (offline turn-by-turn with voice, search by name/type/coordinates, GPX, speed limits, satellite, contour lines and hillshade via a plugin), Organic Maps and CoMaps (offline turn-by-turn for walking, cycling, and car with voice, public transport, multi-stop route optimization, elevation profiles, offline search).

Note on the public OSM tile server: its usage policy forbids offline use and bulk download (prefetching tiles for later use), and requires a valid identifying User-Agent and visible license attribution. Wander no longer requests it: the React maps moved to the self-hosted vector archive, which is a single file that can be cached for offline use where the data license allows. OSM and OpenMapTiles attribution remains visible on every map.

Free alternatives that do allow offline (still OSM-derived data):
- OpenFreeMap (openfreemap.org): fully open-source, public instance free with no request limits; offline downloads allowed up to 3,000 tiles / 50 MB each (with a unique User-Agent); attribution required.
- Versatiles: FLOSS stack (tiles, server, MapLibre rendering), no API keys.
- TileServer GL with OpenMapTiles MBTiles, or Protomaps basemaps via PMTiles: self-hosted or single-file vector tiles, readable in MapLibre GL JS.

## Obtaining the tile data

- Prebuilt extracts (easy): OpenMapTiles/MapTiler downloads (planet, countries, cities as MBTiles), Protomaps basemaps (planet or sub-pyramids), Versatiles download server, OpenFreeMap weekly downloads. Just download the .mbtiles/.pmtiles for the area you need.
- North America as a raw extract: Geofabrik offers the continent as one extract (north-america-latest.osm.pbf, about 20 GB) at https://download.geofabrik.de/north-america/ (country-level extracts under it); no build needed for the data itself.
- Custom area from an existing extract (moderate): take an OSM.PBF extract (e.g. from Geofabrik) for the region/country, then run a tile builder: OpenMapTiles quickstart (`./quickstart.sh <area>`), Planetiler, Martin, or Versatiles. E.g. Germany about 9 minutes on a laptop; Berlin about 1 minute.
- Built for North America (2026-12-10): the 20 GB `north-america-latest.osm.pbf` was converted with Tilemaker and the OpenMapTiles schema into `~/SharedLLM/osm-extracts/north-america-latest.pmtiles` (19.2 GB, PMTiles v3, zooms 0-14, 16 layers, bounds -180..-10 lon and 5..85 lat). The ocean layer is capped at z10 in `tilemaker-config/config-na.json`: the PBF's header bbox is world-shaped and the global coastline shapefile otherwise writes every sea tile at z14 (tens of millions). At z11+ the sea is the style's background. The build ran under `scripts/run_heavy_job.sh` (2 CPUs, 4 GB, no swap, readiness watchdog); it took about 10.5 hours and the watchdog paused it three times when readiness dipped. It is served at `/tiles/north-america-latest.pmtiles` through Caddy (read-only bind mount in `docker-compose.yml`, Range requests); the React maps and the public demo at `/tiles/` render it. The archive covers North America; outside its bounds the maps show only the style background.
- Whole planet or arbitrary bbox (hard): need the planet file (~65 GB) and clip to a bbox (mbtiles-tools copy / osmconvert), or generate the full planet tileset (Planetiler: about 3 h on 16 cores, about 1.5 TB disk; Protomaps basemaps: under 3 h recommended, 64 GB RAM, 1 TB NVMe).

## Gaps, prioritized

P0-0. Routing and search covered less than the map. FIXED (2026-12-11).

Evidence: the tiles cover North America, but OSRM and Nominatim held only Arizona (Nominatim imported 2026-10-06, never refreshed). Points in Denver, Salt Lake City and Los Angeles snapped to Arizona roads 330 to 460 km away, so ETAs were wrong rather than missing, and Nominatim answered "Salt Lake City" with a bridge in Tempe. Adding US West failed: the OSRM build ran out of memory on the CI runner (2026-12-08), and geo had asked for US West only because `map_regions.region_for` took the first leaf region in Geofabrik's index instead of the smallest.

Fill (done): `osrm/regions.txt` is the one list both use (Arizona, New Mexico, Utah, Colorado, Nevada; about 1.1 GB, which CI can build). `region_for` now picks the smallest region by outline, so a trip elsewhere names its state. The OSRM workflow rebuilds monthly (the 1st); `scripts/refresh_map_data.sh` (server cron, the 2nd) merges the same regions into Nominatim with `add-data` and pulls the new OSRM images. Since 2026-12-11 driving also covers California; walking routes cover Arizona only (`osrm/regions-foot.txt`), because the foot network needs the most memory to build. The build machine gets 40 GB of swap and builds on its large disk, so a state that needs more than its 16 GB makes the build slower instead of failing it, and the server reads the graph from disk (`--mmap`) instead of holding it in memory. Remaining: places deleted from OpenStreetMap stay in Nominatim until a full re-import.

P0-00. Family positions went to outside services. FIXED (2026-12-11).

Evidence: geo's `_nominatim` (naming a trip's ends, long-stop notices, trip edits, fuel-price towns) and `_resolve_city_name` fell back to the public `nominatim.openstreetmap.org` whenever the household Nominatim had no answer, so any position outside the covered states was sent out; `_overpass_nearby_pois` (nearby businesses when editing a trip) sent every trip end to the public Overpass API.

Fill (done): naming a position (`reverse`, city names) uses the household Nominatim only; outside its regions the label falls back to coordinates. The public Nominatim may still be asked to `search` text someone typed (an event's address, a ZIP code), only when the caller passes `allow_public=True`, and never with the position bias. Nearby businesses come from the household Nominatim (`layer=poi` reverse lookups at the point and a ring around it, `_nearby_pois`). Tests: `services/geo/tests/test_positions_stay_home.py`.

P0-1. No in-app search (address, POI, place name) with autocomplete. DONE, first version (2026-12-11).

Evidence: no search box in any map UI; places need manual lat/lon; geocoding exists only as internal helpers (`_geocode_place`, reverse geocoding for labels, `/locations/suggestions` for trip editing).

Fill (done): a search box over Wander's family map (`services/ui/src/components/geo/PlaceSearch.tsx`) and in the new-place form. The family's own places match by prefix on the device as you type; addresses, businesses and places come from `GET /api/geo/search` (geo `/search`, `services/geo/place_search.py`), which asks only the household's Nominatim (never the public one: its policy forbids search-as-you-type, and searches would leave the house), biased to the map's view. A result flies the map there with a pin; "Save as place" opens the Places form filled in. Remaining: Nominatim matches whole words only ("Phoenix", not "Phoen"), so server results come after a pause or Enter; Photon would add true type-ahead and typo tolerance.

P0-2. No in-app route with geometry and turn-by-turn. DONE, first version (2026-12-11).

Evidence: ETAs return only `duration_s` and `distance_m`; route between two places uses `map_match.route`, which returns only those two numbers; `GET /trips/{id}/route` returns trace points, not geometry; `MemberDirections` just opens a Google Maps link with `travelmode=driving`.

Fill (done): geo `GET /route?from=&to=&mode=` (gateway `/api/geo/route`, signed-in callers; `services/geo/directions.py`) asks the household OSRM for the full route, up to two alternatives and the steps, and writes each step as a sentence ("Turn left onto Mill Avenue (US 80 Hist)"). A point more than 2 km from any road is `outside_map` instead of a wrong route. On Wander, "Directions" on a family member's card or a search pin draws the route on the family map (the chosen one blue, alternatives grey and tappable) with a panel below: time, distance, arrival, Drive or Walk, the alternatives, each turn, and "Open in maps app" for spoken navigation. The start is your phone's recent fix, or this browser's position. Remaining: spoken turn-by-turn while driving, bike and transit (Valhalla), routes for trip legs.

P0-3. No traffic and no time-dependent routing.

Evidence: OSRM usage is static (fixed profiles; no time-dependent routing); no traffic layer, closures, or speed overlay on any map.

Fill: ingest free traffic (state DOT feeds, Open511, or the `freetraffic` scraper) into Valhalla, or add a traffic overlay layer and traffic-aware ETAs; Valhalla also gives isochrones and matrices.

P1-4. Basemap strategy: self-hosted vector tiles, no public raster tile service, custom light/dark styles. DONE (2026-12-10).

Evidence: the four React map components (`LiveFamilyMap`, `MiniRouteMap`, `TripLocationsMap`, and the day-history map in `DayHistoryCard`) now use MapLibre GL and the shared style in `services/ui/src/lib/vectorMap.ts`; they no longer reference Leaflet, `react-leaflet`, or `tile.openstreetmap.org`. The style reads the self-hosted North America basemap from the Martin XYZ tile server (`/map-tiles/north-america-latest/{z}/{x}/{y}` via Caddy), and the light/dark/auto preference swaps paint values without reloading tiles. The public demo at `/tiles/` uses the same PMTiles archive. The geo standalone page at `/` works from the household LAN through a Caddy-only secret injection; public-proxy traffic remains 403. Label glyphs are self-hosted: Open Sans Regular and SemiBold (OFL, from googlefonts/opensans) are mounted into the `tiles` service and served by Martin at `/map-tiles/font/{fontstack}/{range}` (no `.pbf` suffix: Martin redirects that and the redirect drops the `/map-tiles` prefix); the style's `text-font` names are the ones Martin reports at `/catalog`: `Open Sans Regular` and `Open Sans SemiBold`.

Fill (done): Martin XYZ tile server, React MapLibre migration, self-hosted fonts, all 16 OpenMapTiles layers rendered in both light and dark variants. Remaining optional work: add a fallback or regional archive for areas outside North America.

P1-5. No offline maps, offline search, offline routing.

Evidence: nothing caches the self-hosted PMTiles archive yet; maps need a network connection to the household server.

Fill: cache the PMTiles archive for offline use where the data license allows; add offline routing profiles, following the OsmAnd/Organic Maps model.

P1-6. No public transit and no multimodal routing.

Evidence: ETA modes are only `driving` and `walking`.

Fill: GTFS import plus Valhalla or GraphHopper multimodal costing.

P1-7. POI search and details are missing (only zones, saved places, and `/locations/suggestions`).

Evidence: `/locations/suggestions` returns POIs within about 250 m from the household Nominatim, for trip editing only.

Fill: a POI search (Overpass, Photon, or Pelias) and a place detail panel (address, hours, categories).

P1-8. Family route planning is missing.

Evidence: `/closest` ranks people to a place; ETAs go to a place or a member; there is no multi-stop optimization (school run, pickups) and no "meet at" navigation.

Fill: add an optimized multi-stop route service (Valhalla `/optimized_route` or OsmAnd/Organic Maps multi-stop support) and route from a person's position to a chosen stop.

## Suggested stack

- Tiles: self-hosted OpenMapTiles schema via Martin XYZ tile server. The North America archive (built with Tilemaker as PMTiles) is served by Martin at `/map-tiles/north-america-latest/{z}/{x}/{y}`; the React maps and the public demo at `/tiles/` use it with MapLibre GL (see Obtaining the tile data). Add regional archives for other continents. Label glyphs are self-hosted: Open Sans (OFL) is mounted into the `tiles` service and served by Martin at `/map-tiles/font/{fontstack}/{range}`.
- Tiles (hosted, free): OpenFreeMap (openfreemap.org) - no request limits on the public instance, offline downloads up to 3,000 tiles / 50 MB each.
- Routing: keep OSRM for ETAs and map matching (already deployed); add route geometry and steps via OSRM `/route`, or move to Valhalla when multimodal, traffic, isochrones, or per-request costing is needed.
- Geocoding/search: Photon for search-as-you-type; Nominatim for structured; Pelias if multi-source is wanted.
- Traffic: freetraffic (free sources) or state DOT feeds into Valhalla.

## Sources

- Google Maps Platform documentation: https://developers.google.com/maps/documentation
- MapQuest Platform: http://platform.mapquest.com/
- Leaflet vs MapLibre: https://geoman.io/comparisons/leaflet-vs-maplibre ; https://www.bathyl.com/en/blog/when-to-use-maplibre-instead-of-leaflet ; https://github.com/maplibre/maplibre-agent-skills
- PMTiles for MapLibre GL: https://docs.protomaps.com/pmtiles/maplibre
- OSRM vs Valhalla vs GraphHopper: https://sumguy.com/osrm-vs-valhalla-vs-graphhopper ; https://www.geospatialrouting.com/routing-api-automation-fleet-integration/comparing-routing-engines-for-production
- Nominatim vs Photon vs Pelias: https://sumguy.com/nominatim-vs-photon-vs-pelias ; https://www.geoapify.com/nominatim-vs-photon-geocoder ; https://wiki.openstreetmap.org/wiki/Geocoders
- OsmAnd: https://github.com/osmandapp/OsmAnd ; Organic Maps: https://github.com/OrganicMaps/organicmaps ; CoMaps: https://codeberg.org/comaps/comaps
- OSM tile usage policy: https://operations.osmfoundation.org/policies/tiles/
- OpenFreeMap: https://openfreemap.org/ ; Versatiles: https://versatiles.org/
