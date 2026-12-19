# Weather redesign research and plan

Branch: feat/weather-redesign. Base: microservices. Phase 1 produces a design doc only; do NOT change app code in this phase.

> **Partly historical design record (re-verified 2026-12-18).** Phases 1-5 were
> implemented: `pages/Weather.tsx` renders WeatherBanners, WeatherHero,
> TodayPlanner, ForecastList and DetailTiles, with a WeatherDetailSheet and
> widget tiers in `components/widgets/WeatherWidget.tsx`. Phase 6 (the
> satellite/precipitation map) is NOT built, and Phase 7 verification is
> incomplete. Section 4 remains the feature-loss gate for
> `services/ui/src/pages/Weather.features.test.tsx` — do not rewrite it. The
> API and bus behavior is documented in [../WEATHER.md](../WEATHER.md).

Screenshots: 20+ current (2023-2026) screenshots saved outside the repo under /Users/jeremiahsummers/Code/design-refs/weather/, listed with URLs and dates in SOURCES.md in that folder. Apps covered: Google Weather (Pixel), Samsung Weather (One UI 7/8), Apple Weather (iOS), AccuWeather (Android), CARROT Weather (iOS), The Weather Channel (iOS/Android).

## 1. Patterns to borrow from each researched app

Jarvis keeps its own look, name, icons and colours. Only interaction patterns and information hierarchy are borrowed - no logos, brand names, trademarked icon shapes, or copied assets.

### Google Weather (Pixel) - patterns to borrow

Source: Pixel Weather app (com.google.android.apps.weather), Pixel Tablet/Fold redesign, M3 Expressive, native homescreen widgets.

- Big bold current temperature at the top of the screen, condition icon beside it, high/low underneath. Borrow: hero scale makes the current reading glanceable.
- Condition-driven background colour that matches the weather (gradient shifting by condition and time of day). Borrow: matches Jarvis's existing animated WeatherScene sky; extend it.
- Rearrangeable detail cards: user can long-press and move cards, cannot delete but can reorder. Borrow: dashboard widget customisation and the detail-tile grid on the weather page.
- 10-day forecast as a horizontal/scrollable list with temperature range bars per day. Borrow: 10-day list with temp ranges.
- Precipitation map with radar, animated timeline slider, play/pause, floating bottom sheet. Borrow: satellite/precipitation map phase.
- AI-style one-line weather summary at top (contextual, plain language). Borrow: planning hints already do this; keep and extend.
- Homescreen widgets: "Current weather" and "Forecasted" at multiple sizes, one tap opens the full page. Borrow: Android widget tiers already exist; keep sizes 1x1 to 5x4.

### Samsung Weather (One UI 7 / One UI 8) - patterns to borrow

Source: One UI 7.0 (2025-04), One UI 8.0 leak (2025-04), One UI 8.5 pollen (2025-09).

- Two simplified widget types: "Current Weather And Forecast" and "Weather And Clock", each in four sizes (2x1, 2x2, 4x1, 4x2), fully resizable. Borrow: rationalise Jarvis widget tiers to a small set of resizable sizes.
- Life forecast: activity-specific guidance (running, biking, camping, hiking, gardening, golf, stargazing) with emoji-style visuals and a one-line verdict for the next hours. Borrow: planning hints become activity-aware (goals/insights).
- Detailed metrics with short explainer text: UV index, humidity, wind, dew point, pressure, visibility each get context ("what this means"). Borrow: detail tiles gain a one-line explainer.
- Swipe between saved locations instead of menu digging. Borrow: location switcher on the hero.
- 3D avatar reacting to forecast (One UI 8). Do NOT borrow the avatar itself (trademarked/character), but the idea of a condition-reactive decorative scene is already Jarvis's WeatherScene; keep it abstract.

### Apple Weather (iOS) - patterns to borrow

Source: iOS 16/17 Weather app, Dark Sky integration, iPadOS/macOS Weather.

- Background changes to reflect weather in real time (animated condition scene). Borrow: Jarvis WeatherScene already does this; refine by condition and time of day.
- Hourly forecast with a condition toggle (Conditions / Precipitation / Wind) - tap the strip to switch what the chart shows. Borrow: hourly strip toggle.
- 10-day list where each day shows icon + low/high + a shared temperature-range bar (colour gradient = temperature, slot = full week range, dot = current temp within today's range). Borrow: 10-day list with temperature ranges.
- Minute-by-minute precipitation for the next hour (chart + map overlay + notifications). Borrow: precip detail chart + radar map.
- Severe weather alerts shown directly under the temperature. Borrow: heads-up alerts banner already does this; keep prominent.
- Moon module: current phase, illumination, next full moon, moonset/moonrise, moon calendar. Borrow: moon tile tap-through to lunar detail.
- Averages module: how today compares to historical average. Borrow: trends/insights improvement.
- iPad/macOS: grid of tiles, multi-column on desktop. Borrow: tablet/desktop layouts.
- Weather widgets in three sizes on Home and Lock Screen. Borrow: widget tiers.

### AccuWeather (Android) - patterns to borrow

Source: AccuWeather Android beta redesign (2025-04), app launch (2025-08).

- Colorful filled condition icons on translucent cards. Borrow: restyled detail tiles with colour by condition.
- RealFeel (sun vs shade) feels-like temperature. Borrow: already shows feels_like; keep.
- MinuteCast: hyperlocal minute-by-minute precipitation start/end times. Borrow: precip detail chart.
- More than a dozen maps: radar, lightning, air quality, smoke, wind flow. Borrow: satellite/precip map with layer toggles.
- Today screen: everything on one scrollable page, swipe between sections. Borrow: single-page weather with scrollable sections.

### CARROT Weather (iOS) - patterns to borrow

Source: CARROT Weather v6 (2025-05), MacStories iPad review, TapSmart deep dive.

- Customisable layout: user picks which data sections show and in what order; multiple saved layouts. Borrow: dashboard widget customisation and detail-tile reordering.
- Layout sections as charts: line charts for hourly and daily forecast. Borrow: tap-through detail charts.
- Multiple data sources selectable by the user. Borrow: note as improvement (Open-Meteo primary, optional fallback).
- Personality/snark toggle. Do NOT borrow (Jarvis is a household utility, not a character app).
- iPad multi-column layout (Plain / Multi-Column). Borrow: tablet layout.
- Lock screen and home screen widgets in many sizes. Borrow: widget tiers.

### The Weather Channel - patterns to borrow

Source: TWC mobile app (2024 redesign), RetroCast (2026), CNET feature list.

- Feed-style home surfaceing the three most pertinent items based on location and conditions. Borrow: hero + today planner prioritise the most relevant data.
- Radar map with past and future doppler, layer toggles, transparency slider. Borrow: map tile with layer toggles.
- Health & wellness and outdoor activity sections turning raw data into advice. Borrow: planning hints + activity guidance.
- 15-day forecast option. Borrow: 10-day list (Jarvis keeps 7-day default, expandable).

## 2. New information architecture

Single scrollable weather page (/weather) with these sections, top to bottom:

1. Stale data banner (when forecast is cached and Open-Meteo is not answering).
2. Active weather alerts / heads-up banner (weather reminders that concern the user).
3. Hero: current conditions over an animated sky scene (time of day and condition), big temperature, condition, feels like, high/low, location, refresh and settings buttons.
4. Today planner: planning hints (rain window, best outdoor window, high UV, freeze/jacket) + 24-hour hourly strip with sunrise/sunset markers; tap an hour for that hour's detail.
5. 10-day list: each day shows weekday, icon, precip chance, low-high temperature range bar; tap a day for that day's detail (hour-by-hour, sunrise/sunset, moon).
6. Detail tile grid: UV, wind, humidity, pressure, visibility, precipitation, sunrise & sunset, moon phase, AQI. Each tile tap-through to a dedicated detail chart page (24-hour or 7-day trend for that metric).
7. Satellite / precipitation map tile: small map with radar/satellite layer toggle, user's location marker, attribution; tap to open full-screen map with animated time slider over recent frames.
8. (Admins, tall widget only) Weather and energy insight line.

Dashboard widget (existing sizes small/medium/wide/tall) reuses the same components: hero scene, current temp, hourly strip, week, heads-up, energy line (tall/admin).

Android home-screen widget: same scene renderer, tiers TINY_1X1 through XLARGE_5X4, tap opens /weather.

Settings > Weather: household default / follow my phone / a place I choose, plus units. Unchanged.

Admin > Weather reminders: rain/snow/freeze/heat/wind rules, places, people, actions, test. Unchanged.

Admin > Weather integrations: tracked metrics, hooks to services, insights. Unchanged.

## 3. Mobile-first layouts

Phone first: 360 to 430 px, one thumb, no horizontal scroll, tap targets at least 44 px. Then tablet (portrait and landscape: two or three columns, side-by-side detail) and desktop (multi-column dashboard, detail panes, no stretched single column). Every wireframe comes in phone, tablet, desktop variants, light and dark. Every implementation phase is checked at all three widths.

### 3.1 Phone (360-430 px), light mode

ASCII wireframe (box-drawing characters allowed):

```
+---------------------------------------------+
| [loc] Home                    [refresh][set]|
+---------------------------------------------+
|                                             |
|      animated sky scene (hero)              |
|                                             |
|      72 deg  Partly cloudy                  |
|   Feels like 70 | H 78 | L 54               |
+---------------------------------------------+
| Today's plan:  Rain likely 2-4 PM           |
|                                             |
|  12 PM  1 PM  2 PM  3 PM  4 PM  (scroll)   |
|   72    74    71    68    72  [sun icon]   |
+---------------------------------------------+
| 5-day forecast            [Show 7 days]    |
+---------------------------------------------+
| Mon  [icon] 20%  52..78   >                 |
| Tue  [icon] 60%  55..70   >                 |
| Wed  [icon] 10%  50..82   >                 |
+---------------------------------------------+
| UV 3 Low | Wind 8 NE | Humidity 65%         |
| Pressure 1018 | Vis 10 mi | Precip 0.02 in  |
| Sunrise/Sunset [arc]   |  Moon [phase]      |
+---------------------------------------------+
| [map tile: radar]        [tap for full map] |
+---------------------------------------------+
```

### 3.2 Phone dark mode

Same structure, dark glass panels, scene sky gradient at night, text slate-200/white.

### 3.3 Tablet portrait (600-800 px)

Two columns: left column = hero + today planner + hourly strip; right column = detail tile grid + map tile. 10-day list spans full width below.

```
+-----------------------+-----------------------+
|       HERO (left)     |   DETAIL TILES (r)  |
|                       |                       |
|   [sky scene]         |  UV | Wind | Humidity |
|   72 deg              |---------------------|
|   Partly cloudy       |  Pres | Vis | Precip |
|                       |---------------------|
|                       |  Sun/Sunset | Moon  |
|  Today's plan ...     +---------------------+
|                       |   [map tile]        |
|  Hourly strip         +---------------------+
|  12 1 2 3 4 5 ...     |                     |
+-----------------------+                     +
| 10-day list (full width)                    |
+---------------------------------------------+
```

### 3.4 Tablet landscape (800+ px)

Three columns: hero + planner (left), hourly strip + 10-day (center), detail tiles + map (right). Or hero full width top, three columns below.

### 3.5 Desktop (1200+ px)

Multi-column dashboard: hero top-left spanning, hourly strip top-center, 10-day top-right or below; detail tiles grid center; map full width bottom or side pane. Detail views open as side panes, not full page, so context is kept.

Light and dark variants use the same wireframes; only colours change (glass-panel borders, text tones, scene sky gradient).

## 4. Feature inventory table (nothing lost)

Every feature, data source, integration, setting, action and widget in the current app, mapped to where it lives in the new design.

| # | Feature / data source / integration / setting / action / widget | Current location | New location | Feature-loss check |
|---|---|---|---|---|
| 1 | Current temperature | Weather.tsx hero | Hero | Kept |
| 2 | Condition label + icon | Weather.tsx hero | Hero | Kept |
| 3 | Feels like | Weather.tsx hero | Hero | Kept |
| 4 | Today high/low | Weather.tsx hero | Hero | Kept |
| 5 | Location name | Weather.tsx hero | Hero | Kept |
| 6 | Refresh button | Weather.tsx hero | Hero | Kept |
| 7 | Settings link | Weather.tsx hero | Hero | Kept |
| 8 | Animated sky scene (time of day, condition) | WeatherScene | WeatherScene hero | Kept, restyled |
| 9 | Sun arc + sunrise/sunset | Weather.tsx SunArc | Detail tile + hero | Kept |
| 10 | Stale data banner | Weather.tsx | Top of page | Kept |
| 11 | Heads-up / weather alerts banner | Weather.tsx | Below hero | Kept |
| 12 | Planning hints (rain, best window, UV, freeze, jacket) | Weather.tsx planningHints | Today planner | Kept |
| 13 | 24-hour hourly strip | Weather.tsx hourly strip | Today planner | Kept |
| 14 | Hourly temperature, precip chance, icon | Weather.tsx hourly card | Hourly strip | Kept |
| 15 | Sunrise/sunset markers on hourly strip | Weather.tsx | Hourly strip | Kept |
| 16 | 5-day forecast (expand to 7) | Weather.tsx daily list | 10-day list | Expanded to 10 |
| 17 | Day row: weekday, icon, precip %, low, high | Weather.tsx day row | 10-day list | Kept |
| 18 | Temperature range bar per day | Weather.tsx | 10-day list | Kept |
| 19 | Tap day for hour-by-hour detail | Weather.tsx | 10-day list tap-through | Kept |
| 20 | Detail tile: UV index + level | Weather.tsx tile-uv | Detail tile grid | Kept |
| 21 | Detail tile: wind speed + direction + gusts | Weather.tsx tile-wind | Detail tile grid | Kept |
| 22 | Detail tile: humidity + dew point | Weather.tsx tile-humidity | Detail tile grid | Kept |
| 23 | Detail tile: pressure (hPa) | Weather.tsx tile-pressure | Detail tile grid | Kept |
| 24 | Detail tile: visibility (km/mi) | Weather.tsx tile-visibility | Detail tile grid | Kept |
| 25 | Detail tile: precipitation total + hours | Weather.tsx tile-precip | Detail tile grid | Kept |
| 26 | Detail tile: AQI + PM2.5 | Weather.tsx tile-aqi | Detail tile grid | Kept |
| 27 | Detail tile: sunrise & sunset arc | Weather.tsx tile-sun | Detail tile grid | Kept |
| 28 | Detail tile: moon phase + illumination | Weather.tsx tile-moon | Detail tile grid | Kept |
| 29 | Tap-through detail charts per metric | (none - new) | Detail chart pages | Improvement |
| 30 | Dashboard widget: small (temp, condition, high/low, heads-up) | WeatherWidget small | Dashboard widget | Kept |
| 31 | Dashboard widget: medium (+ feels, wind, humidity, 12h) | WeatherWidget medium | Dashboard widget | Kept |
| 32 | Dashboard widget: wide (+ 7-day) | WeatherWidget wide | Dashboard widget | Kept |
| 33 | Dashboard widget: tall (+ weather and energy, admin) | WeatherWidget tall | Dashboard widget | Kept |
| 34 | Dashboard widget shares /api/weather with Climate widget | useWeather | useWeather | Kept |
| 35 | Android widget: 1x1 (glyph + temp) | WeatherWidget TINY_1X1 | Android widget | Kept |
| 36 | Android widget: 2x1 (+ range) | WeatherWidget COMPACT_2X1 | Android widget | Kept |
| 37 | Android widget: 2x2 (+ label, feels, hint) | WeatherWidget SQUARE_2X2 | Android widget | Kept |
| 38 | Android widget: 3x1/4x1 (+ 4-5 hours) | WeatherWidget WIDE_3X1 | Android widget | Kept |
| 39 | Android widget: 4x2 (+ hours, hint) | WeatherWidget MEDIUM_4X2 | Android widget | Kept |
| 40 | Android widget: 4x3 (+ 5-day, sunrise/sunset, moon) | WeatherWidget LARGE_4X3 | Android widget | Kept |
| 41 | Android widget: 5x4 (+ UV, wind) | WeatherWidget XLARGE_5X4 | Android widget | Kept |
| 42 | Android widget: responsive SizeF mapping (Android 12+) | WeatherWidget | Android widget | Kept |
| 43 | Android widget: options-based sizing (Android 9-11) | WeatherWidget | Android widget | Kept |
| 44 | Android widget: tap opens /weather | WeatherWidget | Android widget | Kept |
| 45 | Android widget: refresh button on larger tiers | WeatherWidget | Android widget | Kept |
| 46 | Android widget: cache age / stale label | WeatherWidgetTiers | Android widget | Kept |
| 47 | Settings > Weather: household / follow / own place | WeatherSettingsPanel | Settings > Weather | Kept |
| 48 | Settings > Weather: units (imperial/metric) | WeatherSettingsPanel | Settings > Weather | Kept |
| 49 | Settings > Weather: Use where I am (geolocation) | WeatherSettingsPanel | Settings > Weather | Kept |
| 50 | Settings > Weather: saved places picker | WeatherSettingsPanel | Settings > Weather | Kept |
| 51 | Admin > Weather reminders: rain/snow/freeze/heat/wind | WeatherRemindersPanel | Admin unchanged | Kept |
| 52 | Reminder: threshold, hours, place, people, notify | WeatherRemindersPanel | Admin unchanged | Kept |
| 53 | Reminder: Home Assistant service action | WeatherRemindersPanel | Admin unchanged | Kept |
| 54 | Reminder: call service action | WeatherRemindersPanel | Admin unchanged | Kept |
| 55 | Reminder: test (send to phone now) | WeatherRemindersPanel | Admin unchanged | Kept |
| 56 | Reminder: one notice per episode, dedup | services/execution/weather.py | Backend unchanged | Kept |
| 57 | Admin > Weather integrations: tracked sensors/metrics | WeatherIntegrationsPanel | Admin unchanged | Kept |
| 58 | Metric modes: power, counter, mean, on_time | lib/weather.ts | Backend unchanged | Kept |
| 59 | Admin > Weather integrations: hooks to services | WeatherIntegrationsPanel | Admin unchanged | Kept |
| 60 | Weather events: forecast.updated, condition.changed, alert.started, day.completed | weather_bus.py | Backend unchanged | Kept |
| 61 | Weather vs energy correlations + insights | WeatherIntegrationsPanel | Admin unchanged | Kept |
| 62 | Weather and energy widget line (tall/admin) | WeatherWidget EnergyLine | Dashboard widget | Kept |
| 63 | Open-Meteo forecast source (no key) | services/common/weather.py | Backend unchanged | Kept |
| 64 | Current: temp, feels_like, humidity, wind, gust, pressure, uv, cloud, visibility, dew_point | /api/weather | /api/weather | Kept |
| 65 | Hourly: 48h temp, precip_prob, precip, snow, icon, is_day | /api/weather | /api/weather | Kept |
| 66 | Daily: 7 days high/low, precip, snow, sunrise, sunset, moon, uv_max | /api/weather | /api/weather | Kept |
| 67 | AQI (us_aqi, pm2_5) | /api/weather | /api/weather | Kept |
| 68 | Heads-up (weather reminders for the user) | /api/weather | /api/weather | Kept |
| 69 | Personal vs household forecast | /api/weather | /api/weather | Kept |
| 70 | Stale flag + cache age | /api/weather | /api/weather | Kept |
| 71 | Calendar day weather (icon, high/low) | components/calendar/DayWeather.tsx | Calendar unchanged | Kept |
| 72 | Calendar reminder weather note | services/execution | Backend unchanged | Kept |
| 73 | Watch weather answer | services | Backend unchanged | Kept |
| 74 | Chat weather context | orchestrator | Backend unchanged | Kept |

No feature is lost. The 5-day list becomes a 10-day list (expanded). Dashboard and Android widgets keep all size tiers. All settings, reminders, integrations, metrics, hooks, and events are unchanged (backend and admin panels untouched in this phase).

### Improvements (additive, no feature removed)

- 10-day list instead of 5-day (7-day default, expand to 10).
- Tap-through detail charts for each metric (UV, wind, humidity, pressure, visibility, precip, AQI, moon) - 24-hour and 7-day trend sparklines.
- Detail tiles gain a one-line explainer ("what this means") like Samsung.
- Activity-aware planning hints (running, gardening, stargazing verdicts) like Samsung life forecast.
- Satellite / precipitation map tile on the dashboard (new section, new phase).
- Averages comparison (today vs historical) like Apple Weather.
- Hourly strip toggle: Conditions / Precipitation / Wind like Apple Weather.
- Rearrangeable detail tiles like Google Pixel Weather.
- Configurable dashboard widget layout (which tiles show) like CARROT Weather.

## 5. Component plan

### Reused unchanged
- lib/weather.ts: types, weatherIcon, ICON_TONE, round, hourLabel, dayLabel, planningHints, parseLocalIsoTs, formatClock, windCardinal, uvLevel, skyGradient, sceneFor, WEATHER_KINDS, reminder/metric/hook parsing and saving. No API changes preferred.
- hooks/useWeather.ts, useHouseholdWeather: unchanged.
- services/api.ts getWeather, getWeatherEnergy, getMyWeather, setMyWeather, getWeatherCorrelations, getWeatherIntegrations, testWeatherReminder: unchanged.
- WeatherGlyph.tsx, MoonPhaseGlyph.tsx: reused.
- WeatherScene.tsx: reused, restyled slightly (condition-based palette already exists; keep). Add reduced-motion pause already handled.
- WeatherWidget.tsx (dashboard): restructured layout only, same data, same sizes.
- Android: WeatherWidget.java, WeatherScene.java, WeatherSceneRenderer.java, WeatherForecast.java, WeatherWidgetTiers.java: reused unchanged (scene and tiers stay the same).
- Settings panels, reminders panel, integrations panel: unchanged.

### Restyled
- Weather.tsx (the /weather page): new IA, hero, hourly strip, 10-day list, detail tile grid, map tile. Same components (WeatherScene, WeatherGlyph, SunArc, MoonPhaseGlyph) reassembled.
- Detail tiles: add explainer text, colour tone by condition, tap-through navigation.

### Split
- Detail tile content split into tappable tiles that navigate to detail chart pages (new components: UvDetail, WindDetail, HumidityDetail, PressureDetail, VisibilityDetail, PrecipDetail, AqiDetail, SunDetail, MoonDetail). Each shows a 24h or 7-day sparkline chart for its metric.
- Map tile split out: WeatherMapTile (small) + WeatherMapFull (full screen with layer toggles, time slider, location marker, attribution).

### Added
- WeatherMapTile: small radar/satellite map on the page.
- WeatherMapFull: full-screen map with layer toggles (radar, satellite, clouds, temperature), animated time slider, location marker, attribution.
- Detail chart page components (one per metric) with sparkline.
- Activity-aware hint chips in today planner.
- Averages comparison line (today vs historical) on detail pages.

### Data / API changes
Prefer none. All data already comes from /api/weather. The map tiles question is decided in section 6 (gateway-proxied vs direct). No new API endpoints required for phase 1.

### Tests to add
- Weather.tsx: hero renders current temp/condition; hourly strip shows 24 items; 10-day list shows 7 by default, 10 when expanded; detail tiles render all 9 metrics; stale banner shows when data.stale; alerts banner shows when heads_up non-empty.
- WeatherWidget.tsx: all four sizes render without crashing; tall shows energy line only for admin with hub.
- WeatherScene.tsx: sceneFor output drives sky gradient and celestial position; reduced motion pauses animations.
- Android: WeatherWidgetRulesTest (existing) keeps passing; add snapshot test for each tier layout.
- lib/weather.test.ts: existing tests keep passing.
- e2e/weather/weather.spec.ts: existing sweep at 375/412/768/1180/1440 px keeps passing; add map tile visibility at all widths.

## 6. Satellite and precipitation maps

### Candidates evaluated

| Source | Type | Key needed | Cost | Coverage | Update | Attribution | Notes |
|--------|------|------------|------|----------|--------|-------------|-------|
| RainViewer public API | radar + IR satellite tiles, past frames + nowcast | No (public tile endpoint) | Free | Global | 10 min | RainViewer | Recommended primary |
| NASA GIBS / Worldview WMTS | GOES / VIIRS satellite layers | No | Free | Global | varies | NASA | Good fallback, infrared |
| NOAA nowCOAST / NWS MRMS | radar WMS | No | Free | US only | 5-15 min | NOAA | US-only, good radar |
| Open-Meteo | precipitation forecast grids | No | Free | Global | hourly | Open-Meteo | Forecast, not radar imagery |
| OSM / OpenFreeMap base tiles | base map | No | Free | Global | n/a | OSM | Base layer for map |

### Recommendation

Primary: RainViewer public radar + infrared satellite tiles (no key, no cost, global, ~10 min frames, nowcast included). Fallback: NASA GIBS / Worldview WMTS satellite layers (no key, global). For US users NOAA nowCOAST NWS MRMS radar WMS is a higher-quality radar option but is US-only.

### Map tile design

- Small map tile on the weather dashboard (below detail tiles): shows radar or satellite around the user's location, layer toggle (radar / satellite), user's location marker, attribution line ("Map data: RainViewer / NASA"). Tap opens full-screen map.
- Full-screen map: layer toggles (radar, satellite, clouds, temperature), animated time slider over recent frames (play/pause, scrub), user's location marker, correct attribution, zoom in/out.
- Phone: full-screen map on tap, tile is small.
- Tablet: map tile side-by-side with detail tiles; full map in a side pane.
- Desktop: map as a side pane or full-width bottom section; detail panes stay visible.
- Dark mode: map layers use dark tiles where available; attribution stays legible.

### Gateway vs direct

Tiles load directly from the tile provider (RainViewer / NASA), NOT through the gateway.

Why:
- Tile requests are high-frequency (many small tile images per map view). Proxied through the gateway would add latency and cache pressure on the household server.
- Tiles are public, non-personal data (no user location is sent to the tile provider beyond the tile coordinates already implied by the visible viewport; the user's location marker is drawn client-side from the forecast location already in /api/weather).
- No API key needed, so no secret to protect server-side.
- Caching: browser HTTP cache handles tile re-use; the gateway adds nothing.
- CORS: public tile endpoints send CORS headers allowing direct browser access.

The user's exact coordinates are never sent to the map provider - only tile X/Y/Z coordinates are requested, and the location marker is rendered client-side.

### Map phase (own implementation phase)

Standalone phase after the core page rebuild. Adds WeatherMapTile and WeatherMapFull, layer toggles, time slider, attribution, dark-mode tiles, tested at phone/tablet/desktop.

## 7. Implementation phases (one agent job each, each ships working)

Phase 0: Research and plan (this doc). Deliverable: this document + screenshot folder + SOURCES.md. No app code changes.

Phase 1: Rebuild /weather page shell. Reassemble Weather.tsx with the new IA: hero, stale banner, alerts banner, today planner, hourly strip, 10-day list, detail tile grid. Reuse WeatherScene, WeatherGlyph, SunArc, MoonPhaseGlyph. No new data. Ships: full weather page at phone width, light + dark, all existing features present (feature-loss check passes). Checked at 360-430 px.

Phase 2: Tablet and desktop layouts. Responsive grid: tablet portrait/landscape two-three columns, desktop multi-column with detail panes. Wireframes checked at all three widths. Ships: page looks good on phone, tablet, desktop. No feature loss.

Phase 3: Detail charts and tile tap-through. Add detail chart pages for UV, wind, humidity, pressure, visibility, precip, AQI, sunrise/sunset, moon. Each tile on the grid navigates to its chart (24h or 7-day sparkline). Ships: tap-through detail works on all form factors.

Phase 4: Improvements. Activity-aware planning hints, averages comparison, hourly strip toggle (Conditions/Precipitation/Wind), rearrangeable detail tiles, one-line explainers on tiles. Ships: enhanced page, no feature loss.

Phase 5: Dashboard widget re-layout. Restyle WeatherWidget.tsx to match the new visual language (same four sizes, same data). Ships: dashboard widget consistent with the page.

Phase 6: Satellite/precipitation map. Add WeatherMapTile + WeatherMapFull, layer toggles, time slider, location marker, attribution, direct tile loading (not via gateway). Ships: map tile on dashboard and full map on tap, all form factors, dark mode.

Phase 7: Polish and verification. Run check_text_chars.py, run existing tests (Weather, WeatherWidget, WeatherScene, lib/weather, Android WeatherWidgetRulesTest, e2e weather sweep at 375/412/768/1180/1440 px), verify feature-loss table, verify all form factors. Ships: complete redesign ready for code phase 2.

Each phase is small enough for one agent job and ships working (no half-built screens). Order is fixed: later phases depend on earlier ones.

## 8. Verification

- python3 scripts/check_text_chars.py (this doc uses plain ASCII; box-drawing characters only in wireframes).
- One commit: "Weather: redesign research and plan", author JMiahMan <jeremiah@sumemail.com>, no Co-Authored-By, containing only docs/design/WEATHER_REDESIGN.md. Do NOT push.
- Screenshot count reported: 20+ useful screenshots across 6 apps under /Users/jeremiahsummers/Code/design-refs/weather/.
- Phase list: Phase 0 (research/plan) through Phase 7 (polish/verification), as above.
