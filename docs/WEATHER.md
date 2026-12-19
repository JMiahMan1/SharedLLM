# Weather

The household forecast, weather notices sent to phones (the admin's reminder
rules, built-in storms and upcoming events, official warnings and a morning
outlook), the weather on the dashboard and calendar, and the weather measured
against energy use and anything else a sensor or service tracks. One source,
one cache, one event stream, many readers.

## The Weather page

The rebuilt `/weather` page (`services/ui/src/pages/Weather.tsx`) renders
WeatherBanners, WeatherHero, TodayPlanner, ForecastList and DetailTiles, with a
WeatherDetailSheet and the dashboard/weather widget tiers in
`components/widgets/WeatherWidget.tsx`. The page design, the pattern research
behind it and the still-open Phase 6 (satellite/precipitation map) are
documented in [design/WEATHER_REDESIGN.md](design/WEATHER_REDESIGN.md); its
Section 4 is the feature-loss gate for
`services/ui/src/pages/Weather.features.test.tsx`.

## Source: Open-Meteo

Forecasts come from [Open-Meteo](https://open-meteo.com): the server is open
source (AGPL-3.0), the data is CC BY 4.0, and it needs no API key or account.
The public `https://api.open-meteo.com` is used unless the `weather_api_url`
setting points at a self-hosted Open-Meteo (its Docker image serves the same
`/v1/forecast` API), so the stack never depends on a commercial weather
service. Home Assistant's `weather.*` entities are only a fallback for chat and
the watch.

Code:

| File | What |
|---|---|
| `services/common/weather.py` | the Open-Meteo client, the forecast shape, WMO condition codes, degree days, wording |
| `services/execution/weather.py` | location, cache, reminders, the loop, internal routes |
| `services/execution/weather_metrics.py` | the day store: observed weather and every tracked metric, and their analysis |
| `services/execution/weather_bus.py` | events: the Redis stream, hooks to services, reminder actions |
| `services/common/weather_client.py` | how any other service reads weather, pushes a metric or reads events |

## When weather is not set up or not working

Weather is an extra everywhere; nothing depends on it.

- **Dashboard**: the Weather widget shows a calm centred message ("No home
  location for the forecast yet" or "unavailable right now") in its own card;
  the Climate widget simply has no outdoor badge. "No location" is a 404, not
  a 503, so the app does not keep retrying it.
- **Calendar**: days without a forecast (beyond a week, or no forecast at all)
  show exactly what they showed before weather existed.
- **Settings / Admin**: each weather panel says in one line that weather is
  unavailable; saved settings are kept and apply when it is back.
- **Services**: chat and the watch fall back to Home Assistant's weather
  entities; calendar reminders, telemetry snapshots and reports leave the
  weather out; `weather_client` returns `None` or empty instead of raising; a
  hook or action that fails is logged and never blocks the loop. Reminders are
  never sent from a stale forecast.

The hermetic browser suite `e2e/weather/weather.spec.ts` checks all of this at
375, 412, 768, 1180 and 1440 px wide with the weather API erroring, unset,
never answering and empty: no sideways scrolling, no card wider than its cell,
no "Widget failed" and no page errors.

## Location and units

| Setting | Default | Meaning |
|---|---|---|
| `weather_location` | empty | `{"name", "latitude", "longitude"}`, used only on a setup with no home hub. With a hub the forecast is for Home (`zone.home`, which an admin moves on Devices > Rooms & places; re-read every 5 minutes), the one home location, and this setting is ignored |
| `weather_units` | `imperial` | `imperial` (°F, mph, inches) or `metric` (°C, km/h, mm; snow in cm, as Open-Meteo gives it). Each reminder stores the units its threshold was set in (`units`), and changing this converts them, so a 32 °F freeze becomes 0 °C rather than 32 °C |
| `weather_api_url` | empty | Open-Meteo server; empty is the public one |
| `weather_reminders` | `[]` | The reminder rules below |

The admin edits these in **Admin > Users & Devices > Weather reminders** (or
Admin > Integrations as raw settings): that is the **household default**. With
no location at all, `GET /api/weather` answers 404 and the dashboard says an
admin can set one.

### Each person's own place

In **Settings > Weather** anyone can pick one of three:

- **Household default**: the admin's place.
- **Follow my phone**: where their phone is, from the location it already
  shares with the app (`user_location:<name>`, the same fix as the family
  map), rounded to about a kilometre. A fix more than 6 hours old, or
  location sharing paused, falls back to the place they chose, then the
  household's; Settings says so.
- **A place I choose**: typed in, "Use where I am" (once, from the browser),
  or one of Wander's saved places.

They can also pick their own units. Identity stores the choice per person
(`UserWeatherSetting`, a new table, so nothing to migrate;
`GET/PUT /api/users/me/weather` with `location`, `follow` and `units`) and is
the one place that works out the effective location
(`GET /api/internal/weather/prefs`, which returns `live: true` when the phone's
fix is used). Execution's `own_forecast` turns that into a forecast for both
`GET /weather/forecast?user=` (the gateway's `GET /api/weather`,
`"personal": true`) and the weather note on that person's calendar reminders,
so the two always agree. If their place cannot be forecast, the household's is
used. Readings about the house itself (the Climate widget's outdoor
temperature) always use the household forecast (`GET /api/weather?household=true`).
Household weather reminders keep the places the admin set them for. Deleting
a user deletes their weather choice.

### Each person's weather notices

Under the place and units on **Settings > Weather** are four switches and a
time. They are stored in the same `UserWeatherSetting` row (`notifications`
and `outlook_time`) and returned by `GET/PUT /api/users/me/weather`:

| Setting | Default | What it controls |
|---|---|---|
| `notifications.storms` | on | Built-in storm and upcoming event notices (thunderstorms, heavy rain, snow, freezing rain, high gusts, extreme heat or cold, a big temperature drop) |
| `notifications.warnings` | on | Official US National Weather Service warnings at home |
| `notifications.outlook` | on for adults, off for children and teens | The morning outlook |
| `notifications.reminders` | on | The admin's `weather_reminders` rules that name the person, or name everyone |
| `outlook_time` | `06:30` | Local household time for the morning outlook |

A missing key uses its default, so a person can switch one thing off without
resetting the others. The switches are per person; the category switches in
Settings > Notifications remain the household-wide mute for all weather
notices. The outlook time uses the household time zone, not each person's
phone zone.

## Forecast and cache

Execution caches each location's forecast in Redis
(`weather:forecast:<lat>,<lon>:<units>`): fresh for 15 minutes, kept 6 hours.
When Open-Meteo does not answer, readers get the last forecast marked
`stale` (the widget says so); reminders are never sent from a stale forecast.

The forecast shape (`parse_forecast`): `current` (temperature, feels like,
humidity, wind, gusts, WMO code as `label` and `icon`), `hourly` (48 hours from
the current one: temperature, rain chance and amount, snowfall, gusts) and
`daily` (7 days: high, low, rain chance and total, snow, gusts, sunrise,
sunset). Every hour and day carries `ts` (epoch seconds) next to its local time.

## Weather reminders

A rule sends a `weather` notice to the people it names (empty = everyone) when
the forecast meets it within the next `hours`:

| `kind` | Looks ahead (default) | `threshold` (imperial / metric) | Triggers on |
|---|---|---|---|
| `rain` | 12 h | 60 / 60 % | any hour with at least that chance, or measurable rain (0.04 in / 1 mm) |
| `snow` | 24 h | 0.5 in / 1 cm total | at least that much snow across the window |
| `freeze` | 24 h | 32 °F / 0 °C | any hour at or below |
| `heat` | 24 h | 95 °F / 35 °C | any hour at or above |
| `wind` | 12 h | 40 mph / 65 km/h | gusts at or above |
| `thunderstorm` | 12 h | none | an hour with thunder, lightning or hail |
| `heavy_rain` | 12 h | 0.2 in / 5 mm an hour | an hour at or above, or a very wet day |
| `freezing_rain` | 12 h | 0.1 in / 2.5 mm | freezing rain, ice pellets or sleet |
| `cold` | 24 h | 10 °F / -12 °C | any hour at or below |
| `temperature_drop` | 24 h | 20 °F / 11 °C | the temperature falls that much within six hours |
| `combined` | 12 h | none | the hours that meet the rule's own `conditions` |

The first five are the rules that existed before; their JSON still works
unchanged and their notices read the same. A rule may also put `conditions` on
any kind to narrow it, for example only a thunderstorm with wind.

```json
{"id": "hay", "kind": "rain", "title": "Cover the hay before rain",
 "note": "About {amount} {precip_unit} from {start_time}; {chance}% chance.",
 "people": [], "roles": ["everyone"], "hours": 12, "threshold": 60, "lead_time": 3,
 "acknowledge": true, "followup": {"hours": 3, "title": "Did you cover the hay?"},
 "location": {"name": "Barn", "latitude": 36.0, "longitude": -86.8}}
```

- **One notice per episode.** Once a rule has fired, hits whose first hour is
  within 6 h (rain, wind) or 12 h (snow, freeze, heat) of the last hit seen are
  the same weather and send nothing. Only the first spell in the window counts
  (hits further apart than that are separate spells), so tonight's freeze and
  tomorrow night's each get a notice. State is in Redis `weather:rule_state`, so
  a restart does not repeat a notice; telemetry's `once` key
  (`weather:<rule>:<first hour>`) guards the same. A round telemetry refused is
  retried on the next one.
- **Wording.** "Rain likely from 3 PM (80% chance, about 0.30 in). Tarps are in
  the barn." / "Barn: Down to 25°F around 5 AM tomorrow." The rule's `title` is
  the notice title; `tag` is `weather:<rule>`, so a newer notice replaces the
  older one on the phone. Rain, thunderstorms and heavy rain are priority 3,
  the others 4 unless the rule sets `priority` (1 to 5).
- **Messages.** `title` and `note` may use `{start_time}`, `{end_time}`,
  `{amount}`, `{rain}`, `{snow}`, `{gust}`, `{wind}`, `{chance}`, `{temp}`,
  `{high}`, `{low}`, `{threshold}`, `{location}` and `{rule}`. A note using at
  least one placeholder is the whole message (the forecast sentence is not added); a
  note without placeholders is appended after the forecast sentence, as before.
  An unknown name becomes empty.
- **Where.** `location` empty is home; the admin panel offers Wander's saved
  places, so the hay can be watched at the barn rather than the house.
- **Lead time and start.** `lead_time` (hours, 0 to 48) holds the notice until
  the event is that close; `when_started: true` holds it until the first hour
  has begun. Both keep the episode state, so the notice goes once when it is
  allowed, not repeatedly.
- **Conditions.** `conditions` is `{"match": "all" | "any", "items": [...]}`
  (a bare list means `all`). An item is `{"field", "op", "value"}`. Fields:
  `gust`, `chance` (rain chance), `temp`, `precip`, `snow`, and the yes/no
  facts `thunderstorm`, `raining`, `snowing`, `windy`, `freezing`. Ops:
  `>=`, `<=`, `>`, `<`, `==`, `!=`, and `is` / `is_not` for the facts. A
  `combined` rule without conditions never fires. For example gusts over
  30 mph and at least a 60% rain chance:

  ```json
  {"id": "windy_wet", "kind": "combined", "title": "Windy and wet",
   "conditions": {"match": "all", "items": [{"field": "gust", "op": ">=", "value": 30},
                                            {"field": "chance", "op": ">=", "value": 60}]}}
  ```

- **Who.** `people` names accounts. `roles` adds `parents` (an admin, or a
  father or mother), `adults` (not a child or teen), `kids` (a child or teen)
  and `everyone`. Neither people nor roles means everyone in the household.
  Identity's roles are read once a minute. The `notifications.reminders`
  switch still lets each person mute household reminders.
- **Quiet hours.** `quiet_hours: true` holds the notice during the household's
  quiet hours (10 PM to 7 AM) and sends it when they end; the rule keeps its
  place in line meanwhile.
- **Acknowledge and follow-up.** `acknowledge: true` adds an Acknowledge button
  to the notice (callback `weather_ack`, `POST /api/weather/ack`). With
  `followup: {"hours": 3, "title": "...", "note": "..."}` the rule asks once
  more that many hours after the event started (0.25 to 72) if anyone notified
  has not acknowledged. `POST /weather/ack` records the episode each person
  acknowledged; once everyone has, no follow-up is sent.
- **Test.** The paper-plane button sends the rule to the admin's own phone now
  (`POST /api/weather/reminders/test`), saying what it would report or that
  nothing in the window would trigger it.
- **Examples.** The admin panel offers four examples, added turned Off so
  nothing is sent until the admin enables them: "Cover the hay before rain"
  (rain, everyone, 3 h lead, acknowledge and follow-up), "Check the yard for
  loose items" (thunderstorm with gusts over 30), "Pause watering when rain is
  coming" (a `garden_pause` action) and "Close the garage when it is windy and
  rainy" (combined conditions and a checked garage action).
- People can mute the whole category in Settings > Notifications ("Weather");
  Android has a `jarvis_weather` channel (needs the new APK).

### Actions

A rule may also do something when its weather starts, with or without a notice
(`"notify": false` for action only):

```json
{"id": "barn", "kind": "rain", "title": "Close the barn door", "notify": false,
 "actions": [{"type": "ha_service", "service": "cover.close_cover", "entity_id": "cover.barn_door",
              "if": {"entity_id": "cover.barn_door", "state": "open", "fresh_s": 900}},
             {"type": "garden_pause", "hours": 24, "reason": "Rain is coming",
              "actions": ["water"]},
             {"type": "call", "service": "geo", "path": "/api/hooks/weather"}]}
```

- `ha_service` runs a Home Assistant service with the system account.
  `if` (or `if_state`) checks a state first: `state` is the reading the action
  needs, `fresh_s` the oldest reading it accepts (at least 60 seconds).
  A fresh reading that differs is a quiet skip (the door is already closed).
  A missing, unavailable or stale reading is never acted on: a momentary relay
  must not be toggled blind. The people the rule concerns get a notice saying
  why it did not run.
- `garden_pause` pauses the garden's care schedules whose action is in
  `actions` (default `["water"]`) for `hours` (0.25 to 168), then the schedule
  resumes by itself when the window ends. It calls Garden's
  `POST /internal/weather/pause` and writes a `weather_pause` care log.
- `call` posts the `alert.started` event to a known service (see Events).
- **Origin.** Every device action carries `X-Jarvis-Origin: weather rule <title>`.
  Home Assistant forwards it, and the Home Hub records it in its
  journal (`GET /api/hub/journal`, admins) and on the `call_service` bus event,
  so the device history says which rule asked. The garden log's
  `performed_by` says the same.
- The admin form has "Send a notice", the home hub action with its optional
  condition, and "Pause garden watering".

### Personal reminders

Anyone can add their own reminders under **Settings > Weather > My reminders**
(`PUT /api/users/me/weather` with `reminders`). A personal reminder watches the
same kinds and conditions, with its own `title`, `note`, `hours`, `threshold`,
`lead_time`, `when_started`, `acknowledge`, `followup` and `quiet_hours`. It
only ever notifies its owner and can never run an action or change a schedule,
so recipient and action fields are not stored. Identity keeps at most 20 per
person, sanitised the same way the household rules are parsed. Execution merges
them into each reminder round with ids starting `personal-`.

## Storms and upcoming events

No extra source and no admin setup: the same Open-Meteo forecast is scanned for
eight built-in events, first spell first, in the next 24 hours
(`detect_events`). The thresholds are in the household's units.

| `kind` | Triggers on |
|---|---|
| `thunderstorm` | WMO code 95, 96 or 99, or the storm icon |
| `heavy_rain` | 0.2 in / 5 mm in an hour, or 1 in / 25 mm in the day |
| `snow` | 0.5 in / 1 cm across a spell |
| `freezing_rain` | WMO code 56, 57, 66 or 67, or sleet with precipitation |
| `wind` | gusts 40 mph / 65 km/h |
| `heat` | 95 °F / 35 °C |
| `cold` | 10 °F / -12 °C |
| `temperature_drop` | 20 °F / 11 °C colder within six hours |

A notice goes out ahead of the event with the window in its title and the
useful number in its body: "Thunderstorms likely 3 PM to 6 PM. Gusts to 35 mph
possible.", "Heavy rain 2 PM to 5 PM, about 0.4 in.", "Turning much colder",
"Down 25°F by 4 PM." The title is short enough for the phone; the full wording
is the body. Each kind is a `weather` notice with tag `weather:event:<kind>` and
category `weather`, and opens `/weather?day=today`.

- **One notice per spell.** State is in Redis `weather:event_state`. A spell
  whose start moves by two hours or less stays quiet; a bigger move sends one
  "Update:" notice. A spell that disappears before it ends sends one quiet
  "All clear:" notice (priority 2). The next pass catches a later spell once
  the first has ended, so two rounds of storms in a day are two notices.
- **Quiet hours.** Event notices are not sent between 10 PM and 7 AM household
  local time. The state is left untouched, so an event still ahead at 7 AM is
  announced then; one that came and went overnight is not.
- **Per person.** `notifications.storms` switches them off for that person;
  telemetry's `weather` category switch still mutes all weather notices.

## Official warnings

For the home location, execution asks the US National Weather Service
(`https://api.weather.gov/alerts/active?point=<lat>,<lon>`, free and keyless)
once every pass. The `User-Agent` names Jarvis and a generic contact
(`weather@localhost`), never a person's email. Alerts are parsed from the
GeoJSON answer by `parse_nws_alerts`.

| NWS severity | What happens |
|---|---|
| Extreme | Notice at priority 5, through the high-importance warning channel, even during quiet hours (a tornado warning) |
| Severe | Notice at priority 4, held during quiet hours |
| Moderate | Notice at priority 3, held during quiet hours |
| Minor, Unknown | No immediate notice; listed in the morning outlook only |

- **One notice per alert id**, tag `weather:alert:<id>`, opening
  `/weather?alert=<id>`. An alert whose severity rises sends one "Update:"
  notice; one that expires, is cancelled or drops out of the active list sends
  one quiet ended note. State is in Redis `weather:alert_state`.
- **Outside the US or an NWS failure**: a 404 or any other failure is logged at
  info and skipped; nothing is sent and nothing retries tightly. No other
  country's alerts are invented.
- **Another provider later**: `fetch_alerts(loc, provider=...)` looks the name
  up in `ALERT_PROVIDERS`. MeteoAlarm, say, only adds a fetch and parse
  function behind the same interface. The category is `weather_warning`, which
  has its own high-importance Android channel (`jarvis_weather_warning`).
- **Per person.** `notifications.warnings` switches official warnings off for
  that person.

## Morning outlook

Once a day at each person's `outlook_time` (default 06:30 household local;
off by default for children and teens), execution sends one `weather` notice:

- Title: "Today: 72°F and sunny, rain after 5".
- Body: today's high and low, the sky by morning, afternoon and evening, rain
  chance and when it starts, the strongest gust, peak UV, sunrise and sunset,
  any active official warnings, and the first planning hint from the forecast
  ("Bring a jacket tonight.", "Best outdoor window 10 AM to 3 PM.").

The last-sent local date is in Redis `weather:outlook_sent`, field per person,
so a restart, or a second pass, never sends it twice. A pass between the chosen
time and noon sends it (or within four hours for a chosen time after noon); a
service that was down all morning does not send a stale outlook at dinner.
The outlook is the one scheduled digest that is allowed inside quiet hours,
because the person chose its time; the automatic event and warning notices
still observe 10 PM to 7 AM. The admin's own reminder rules run when their
forecast condition is met, including overnight, because an admin wrote them
for that weather. `notifications.outlook` switches it off.

## Calendar

Every calendar view shows each day's weather from the same forecast: a small
icon (sun, cloud, rain, storm, snow) and the high/low. Agenda puts it under the
date, Week in each day's header (the low wraps under the high when the column
is narrow), Month beside the date on wide screens and as the icon alone in the
phone's month grid, and Day as a full line ("Clear 78° / 57°", plus the rain
chance when it is 20% or more). The forecast reaches about a week ahead; other
days show nothing (`components/calendar/DayWeather.tsx`).

Each day also carries `cloud` (mean cloud cover, %) and `night_cloud`: the
mean cloud cover from 9 PM that evening to 2 AM the next morning, worked out
from the whole hourly answer (seven days, not just the 48 hours kept), or null
when fewer than half of those hours are in the forecast. Each hour carries
`cloud` too. See [BELOVED.md](BELOVED.md).

## Dashboard

The **Weather** widget (`components/widgets/WeatherWidget.tsx`, shown to
everyone by default, children included):

- `small`: current temperature, condition, today's high and low, and the first
  heads-up title.
- `medium`: adds feels like, wind and humidity, the person's **heads-up** (the
  reminders that concern them, as they stand now; nothing is sent from here)
  and the next 12 hours with rain chances.
- `wide`: adds the 7-day forecast.
- `tall`: for admins, adds **Weather and energy** (below).

The **Climate** widget shows the outdoor temperature beside the thermostats
from the same query (`hooks/useWeather.ts`), so the dashboard makes one
request for both.

## Weather against anything: metrics

Every 15 minutes the loop records the observed weather (time-weighted outdoor
temperature, min, max, rain that fell, hours of rain or snow, humidity) and
every tracked metric in the local day's Redis hash `weather:day:<date>` (kept
400 days). A metric comes from one of three places, and all are analysed alike:

| Source | How | Examples |
|---|---|---|
| Built in | sampled from Home Assistant each pass | `energy_kwh` (devices enrolled for power tracking, read like the energy telemetry loop: `handlers/telemetry.power_watts`), `heat_hours` / `cool_hours` (one hour per zone per hour running), `indoor_temp` |
| Home Assistant sensors | the `weather_metrics` setting, **Admin > Weather integrations > Track a Home Assistant sensor** | solar (`power`), water or gas meter (`counter`, the day's increase), barn humidity (`mean`), well pump (`on_time`) |
| Any service | `POST /weather/metrics` or `weather_client.push_metric(...)`; the first push registers it | steps, eggs collected, hay bales used |

```json
[{"name": "solar_kwh", "label": "Solar", "entity_id": "sensor.solar_power", "mode": "power"}]
```

Sampled values are weighted by the time since the previous sample (capped at
30 min, so a gap is not counted as usage). A day's value is the metric's
aggregate: `sum`, `mean`, `max`, `min` or `delta` (last minus first).

`GET /api/weather/correlations?days=60` (admins) analyses every metric the
same way over finished days: daily values; a least-squares fit **value =
baseline + slope × degree days** (base 65 °F / 18 °C; days covered less than
80% are left out, partly covered sums are scaled to a full day); the
correlation with temperature and with rain; the average on rainy against dry
days; plain-sentence insights (only what the data supports: r² ≥ 0.3, or a 15%
wet/dry difference); and the coming week projected from the forecast. Admin's
**Weather integrations** panel shows the insights.

`GET /api/weather/energy` is the dashboard's card built from the same report
(yesterday's kWh, heating and cooling hours and outdoor average, the
kWh-per-degree-day fit, the week's expected kWh). Only devices enrolled for
power tracking count, so the figures are the tracked load, not the meter.

## Events and hooks: weather for other services

Execution publishes every weather event once (`weather_bus.publish`):

| Event | When | Data |
|---|---|---|
| `forecast.updated` | each fresh fetch of the home forecast | temp, label, icon, high, low, rain chance, summary |
| `condition.changed` | the condition at home changes (clear to rain) | from, to, label, temp |
| `alert.started` | a reminder rule begins a new episode | rule, kind, title, body, starts_at, people, location |
| `day.completed` | the first pass of a new local day | the finished day's weather and every metric |

They reach other services three ways, none of which needs code here:

1. **The Redis stream `weather:events`** (capped at 2000). Read it with
   `XREAD` / `XREADGROUP`, or `weather_client.events(after=last_id)`.
2. **Hooks**, the `weather_hooks` setting (**Admin > Weather integrations >
   Send weather events to a service**): each matching event is POSTed as
   `{"event", "data", "ts", "id"}` with `X-Internal-Secret`.

   ```json
   [{"id": "barn", "events": ["alert.started"], "service": "geo",
     "path": "/api/hooks/weather", "filter": {"kinds": ["rain"], "rules": ["hay"]}}]
   ```

   `service` must be one this deployment knows: every `*_SVC_URL` in
   `services/config.py`, read each time, so a service added later is a valid
   target (and appears in the admin list) as soon as its URL is configured. The
   path must be a plain absolute path; anything else is dropped.
3. **Rule actions** (above).

## Using weather from a service

```python
from services.common import weather_client as weather

now = await weather.current()                    # {"temp", "label", "icon", ...} or None
fc = await weather.forecast(latitude=36.0, longitude=-86.8)
line = await weather.summary()                   # "Clear, 61°F. High 78°, low 57°."
day = await weather.day("2026-11-02")            # that day's weather and metrics
rep = await weather.correlations(days=60)        # every metric against the weather
await weather.push_metric("eggs", 11, unit="eggs")   # analysed against the weather from now on
events, last = await weather.events(after=last)  # forecast.updated, alert.started, ...
```

Every call returns `None` or an empty result instead of raising.

## Telemetry

- **Snapshots**: the energy telemetry loop adds `outdoor_temp` and `weather`
  (the condition) to every power snapshot it sends identity, so every device's
  series can be read against the weather. Identity's telemetry analysis adds
  the outdoor average, min and max and the device's average power in the warmer
  and colder halves of the window, and the prompt asks whether the weather
  explains the use.
- **Reports**: power and health reports (telemetry service) carry the window's
  daily weather and the correlation insights, and the prompt asks how much of
  the use the heat or cold explains (power) or whether weather explains a dip
  (health).

## Other uses

- **Chat**: weather questions get the Open-Meteo forecast as context
  (`orchestrator._fetch_weather_context`), falling back to Home Assistant's
  weather entities.
- **Watch**: the weather button answers from the same forecast
  ("Partly cloudy, 60°F. High 78°, low 57°. Rain likely from 3 PM (80%).").
- **Calendar reminders**: a timed event's reminder adds "Rain likely (70%),
  54°F." when rain, storms or snow are forecast for its start, at the person's
  own place when they set one.
- **Calendar**: each day's icon and high/low (above).

## API

Gateway (`services/gateway/weather_routes.py`):

| Route | Who | What |
|---|---|---|
| `GET /api/weather` | anyone signed in | the caller's forecast (their own place or phone, else home) plus their `heads_up`; `?household=true` is always home |
| `GET /api/weather/alerts` | anyone signed in | active NWS alerts for the caller's resolved location |
| `GET /api/weather/energy?days=` | admins | the weather-vs-energy report (1-400 days) |
| `POST /api/weather/reminders/test` | admins | `{"rule": {...}}`; sends it to the caller now |
| `POST /api/weather/ack` | anyone signed in | `{"rule", "episode"}`; acknowledges a weather reminder as the caller (stops the follow-up) |
| `GET /api/weather/correlations?days=&metric=` | admins | every metric (or one) against the weather |
| `GET /api/weather/integrations` | admins | events, known services, metric modes, every metric (for the admin screen) |
| `GET/PUT /api/users/me/weather` | anyone signed in (identity) | the caller's `location`, `follow` (their phone), `units`, `notifications` (`storms`, `warnings`, `outlook`, `reminders`), `outlook_time` and `reminders` (their own personal reminders); null or a missing key = the house or age default; `live` says the phone's fix is in use |

Execution (internal, `X-Internal-Secret`): `GET /weather/forecast`
(optionally `?latitude=&longitude=&name=&units=`, or `?user=` for that person's own), `GET /weather/heads-up?user=`, `GET /weather/alerts?user=`,
`GET /weather/context` (`text` for prompts, `summary` for the watch),
`GET /weather/energy?days=`, `GET /weather/correlations?days=&metric=`,
`GET /weather/day/{date}`, `GET/POST /weather/metrics`,
`GET /weather/events?after=&count=`, `GET /weather/integrations`,
`POST /weather/reminders/test`, `POST /weather/ack`.
Garden (internal): `POST /internal/weather/pause` (`{hours, reason, actions, plant_ids?, origin?}`).
Home Hub: `GET /api/hub/journal?limit=` (admins).
Identity: `GET /api/internal/weather/prefs?username=` (includes `reminders`).

## Operations

```bash
docker logs --since 1h sharedllm_execution 2>&1 | grep '\[weather\]'
docker exec -i sharedllm_redis redis-cli --scan --pattern 'weather:*'  # read-only look at the cache, state and day store
docker exec -i sharedllm_redis redis-cli HGETALL weather:event_state  # announced storm and event spells
docker exec -i sharedllm_redis redis-cli HGETALL weather:alert_state  # official warnings already announced
docker exec -i sharedllm_redis redis-cli HGETALL weather:outlook_sent  # each person's last outlook date
docker exec -i sharedllm_redis redis-cli XREVRANGE weather:events + - COUNT 5  # the latest events
```

Tests: `services/common/tests/test_weather_forecast.py`,
`services/common/tests/test_weather_client.py`,
`services/execution/tests/test_weather_reminders.py`,
`services/execution/tests/test_weather_notifications.py`,
`services/execution/tests/test_weather_metrics_bus.py`,
`services/gateway/tests/test_weather_routes.py`,
`services/identity/tests/test_telemetry_weather.py`,
`services/telemetry/tests/test_report_weather.py`; the UI's `lib/weather.test.ts`,
`WeatherWidget.test.tsx`, `DayWeather.test.tsx`, `WeatherSettingsPanel.test.tsx`,
`WeatherRemindersPanel.test.tsx`, `WeatherIntegrationsPanel.test.tsx`; and the
browser sweep `e2e/weather/weather.spec.ts`
(`npx playwright test -c playwright.local-desktop.config.ts e2e/weather`).
