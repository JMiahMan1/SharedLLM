# Health Hub: the best of the health apps in one

Status: **live, partially built (updated 2026-12-02): phases 1-5 core, cycle tracking (recorded always, shown on request), family sharing/export, the USDA food seed, digital wellbeing (Phase 10) and digital guardianship (Phase 11) are deployed; the last open non-device items (the Jarvis-use card, the adult `digital` share scope and a parent ringing a child's phone) are built.** The live commit is recorded in the project's local handover notes, which are kept out of the repository.
Companion plans: `docs/RECIPES.md` (Phases 10-11 carry the recipe-nutrition and
calorie-budget work that this hub consumes), `docs/HEALTH_STEPS.md` (step counting,
already live).

## Implementation status

The hub is a new `health` service (`services/health`, port 8011) with its own
SQLite store, proxied through the gateway at `/api/health/*`. It deliberately
does **not** copy activity: steps, workouts and distance stay in `geo`, and the
Today screen composes geo's number under its existing query key.

Built in this pass:

- **Profiles** per family member: birth year, height, sex, activity, goal,
  units, kid mode, sleep need, water goal, weekly active minutes.
- **Open metric store**: batch ingestion with a `source` on every reading,
  canonical units (lb->kg, oz/cup/L->ml, h->min), sanity bounds, and idempotent
  device replay via `external_id`. This is the Health Connect/wearable door:
  a future bridge posts the same shape; no schema change is needed.
- **Manual inputs** for sleep, weight, resting heart rate and water, so the hub
  works with no device at all.
- **Sleep score** from duration + efficiency + how it felt, with explicit
  confidence and missing signals.
- **Readiness** from sleep, resting HR against the person's own 30-day median,
  and the morning energy/mood/soreness check-in. No signals means no score.
- **Nutrition**: OpenFoodFacts search, barcode lookup, manual entry, per-meal
  day view, per-serving macros, density guides, calorie range from Mifflin-St
  Jeor, and guidance-only ranges for minors (never a deficit).
- **Cycle tracking, recorded always, shown on request**: period dates, flow,
  symptoms, mood/energy, BBT and ovulation-test logs are stored per person as
  soon as they arrive, whether or not the owner has switched the panel on - a
  child's data is never lost to an opt-in that was never tapped. The
  `enabled` setting is a display/exposure flag only: it decides whether the
  cycle panel is shown to the owner and whether the scope may be shared, and
  the panel appears only for a profile whose sex is `female`. Phase, cycle day,
  next-period estimate and confidence are computed from logged dates (explicit
  averages or observed 15-90 day gaps). Irregular cycles are described, not
  diagnosed. Fertile windows are deliberately not predicted: every surface says
  estimates only, not contraception or medical advice. The family projection
  shares at most phase/next-period, never flow, symptoms, notes, period dates
  or the cycle day (today minus it is the last period's start), and not the
  owner's own estimate text; a test pins the projected keys. On Health -> Today
  each shared scope (sleep, food, cycle) gets its own line, and a viewer in kid
  mode gets "food logged" without a calorie number. An adult can
  share with a spouse, who also sees short phase-aware suggestions for being
  supportive, labelled as general ideas rather than medical advice.
- **Family roles and sharing**: `father`, `mother`, `child`, `teen`,
  `adult_child`, `other` on the Identity account, with `family.manage` for a
  Home manager/mother. Minors keep circle activity sharing on (locked in the
  UI and refused by the API); an adult child may opt out. Cycle sharing for a
  minor is limited to the one linked mother account. See
  [ROLES.md](ROLES.md).
- **Family sharing** per scope (`sleep`, `nutrition`, `cycle`, `digital`,
  `fasting`), off by default; only explicitly granted scopes are projected.
  Digital and fasting shares are limited by role/age rules in the API. Export
  returns all of one person's data as JSON.
- **UI**: `Today / Fitness / Sleep / Nutrition / Health` tabs. Today is a
  configurable dashboard grid (reorderable/hideable cards) with metric detail
  pages under `/fitness/:metric` (for example `/fitness/steps`,
  `/fitness/sleep`, `/fitness/nutrition`). Fitness keeps hourly step charts,
  workouts, achievements and the family activity feed.

Built since: recipe-first logging (a recipe or tonight's planned dinner logs
to Health with a portion picker; Phase 4), the weekly digest (Phase 5) and the
weekly family challenge (Phase 7).

Built on Android (needs an APK built after this change and a real-phone check, see Phase 2):
Health Connect import of sleep, resting heart rate, HRV, weight and walks/runs/rides.

Also built on Android (same caveat, Phase 8): the *Health today* home-screen widget.

Built since on the server and web (2026-10-24): per-metric switches, kid-mode hiding, the
fasting window, weekly active minutes, streaks, micro-lessons, coach surfaces (weekly goals in
`health`; the chat answers themselves are the gateway's agent loop; the UI's daily reminders
stay ordinary timers created from the UI, while the server-side coach — hydration, sleep and
movement nudges, daily or interval, quiet-hours aware — lives in `services/health/coaching.py`
behind `/coaching/rules` and a recurring automation-bus tick; `/lessons` still has no endpoint),
cheers and share-my-day, the dashboard's Health today card, plan <-> log
<-> shopping list, calendar workouts, and photo and voice food logging.

Built since (2026-10-25, the last open non-device items): **what you do in Jarvis** (a member's
own in-app use, Phase 10; `services/common/jarvis_use.py`, `GET /api/activity/use`,
`JarvisUseCard`, tests `services/common/tests/test_jarvis_use.py`,
`services/telemetry/tests/test_telemetry_activity.py`, `services/gateway/tests/test_usage_proxy.py`,
`services/ui/src/components/health/JarvisUseCard.test.tsx`); the **adult `digital` family share
scope** (a grown member may open their own phone use to someone; the health store keeps the grant
and the gateway fills the day's screen time in from telemetry; tests
`services/health/tests/test_api.py::TestSharingAndExport`,
`services/gateway/tests/test_health_hub_gateway.py`,
`services/ui/src/components/health/SharedWithYouCard.test.tsx`); and a **parent ringing a child's
phone** (a parent's Find my phone on the family member page; `POST /api/guardian/find-phone/{user}`,
tests `services/gateway/tests/test_push_senders.py`,
`services/ui/src/components/member/FindPhoneCard.test.tsx`).

Not built yet, and not pretended otherwise: a veg-servings challenge (a logged food keeps no
food category to count from; see Phase 7). Step goal days are a challenge kind since 2026-10-24.

The goal: one local, family-first Health tab that pulls the strengths of the apps
the family has used - Noom, Google Health (formerly Fitbit), MyFitnessPal and friends -
into the app that already has steps, recipes, a calendar, a chat coach and a family hub.

## Strengths worth copying

| Source | What it does best | How Jarvis adopts it |
| --- | --- | --- |
| **Noom** | Psychology-first habit building: bite-sized daily lessons, a personalized calorie range, green/yellow/orange calorie-density colours, water tracking, step goals that ramp up, check-ins with a coach, weekly commitments | Daily micro-lessons on the Health tab; Mifflin-St Jeor calorie range with an optional gentle deficit for adults; density colours as *guides, not verdicts*; water log; weekly goals; Jarvis chat as the coach, grounded in the day's data |
| **Google Health (Fitbit)** | Clear four-tab layout (Today / Fitness / Sleep / Health), customizable metric dashboards, Sleep Score, Daily Readiness (HRV + sleep + recent activity), Active Zone Minutes, a flexible **weekly** cardio target instead of rigid daily goals, aggregation through Health Connect, family leaderboards, AI coach | Same tab shape, per-user pinned metric cards; Sleep and Readiness cards from Health Connect data when a phone or watch provides it (manual morning check-in otherwise); weekly activity targets; Android Health Connect import; family leaderboards and challenges |
| **MyFitnessPal** | The 14M+ food database and fast search, barcode scanning, Meal Scan (camera), voice logging, recipe importer + recipe builder (bulk-paste ingredients to per-serving macros), meal planner, macro goals by gram/percent and per day, per-meal macro breakdowns, fasting tracker, weekly digests, data export | Recipe-first logging: the imported `Recipes/` already carry per-serving macros - a planned dinner logs in one tap with portions; barcode lookup via OpenFoodFacts; photo logging through the family's Alpaca vision (recipes Phase 9 pattern); voice logging through the existing assistant; weekly digest card; macro goals by day with per-meal breakdown |
| **Apple Health** | The aggregation hub: everything in one store, sharing with family, medical records, cycle and medication tracking | One health store per person with family sharing toggles; medical documents are a later, opt-in phase |
| **Strava** | Social motivation: kudos, clubs, segments, challenges | Family cheers and a weekly family challenge (water, sleep, cook nights and step goal days); share a health card to a family chat in one tap |
| **Garmin / Whoop** | Training load, training status, recovery/strain and journal behaviours | Simple fitness-fatigue and readiness once heart-rate data flows in; a "how do you feel" journal when it does not |
| **Cronometer** | Honest micronutrient tracking on verified data | Show a small set of micronutrients when the data exists, free, no paywall games |
| **WW (WeightWatchers)** | Simplifying decisions with free/ZeroPoint foods | A "free foods" list for snacks and kids, so nobody counts carrot sticks |

## Ground rules

- **Local and free.** No subscription, no ads, no data leaving the house - the same
  promise the rest of Jarvis makes.
- **Adults and kids are different.** Calorie budgets and deficits are adult-only,
  opt-in tools. Kids and teens get balance, habits and guidance ranges - never
  weight-loss targets, weigh-in pressure or moral colouring of food.
- **Guides, not judgements.** Density colours and scores are framing aids; the copy
  must never turn food or a missed day into a failure.
- **Opt-in and quiet.** Every metric can be turned off; empty cards hide; the tab
  starts with what the household actually has (steps today), and grows with data.
- **One day, one screen.** Today answers "how is today going?"; trends live a tap away.

## Design sketch

Original sketch; parts are superseded by the current dashboard implementation (see UI above).

- Tabs: **Today / Fitness / Sleep / Nutrition / Health**.
- Today: originally a fixed steps ring/readiness/sleep/water/next-meal layout; the current Today is a configurable dashboard grid with metric detail pages.
- Fitness: activity log, weekly plan, family challenge, leaderboard.
- Sleep: sleep sessions, score, bedtime reminder (the timer subsystem exists).
- Health: weight trend, measures (resting HR, HRV, SpO2 when available), notes,
  and the family sharing toggles.
- Nutrition: day log with per-meal macros, calorie range for adults, density
  colours, quick add (search / barcode / photo / voice), weekly digest.

## Interface principles (what the best-rated apps prove)

Researched Oct 2026 across Noom, Oura (4.9★ / 164k ratings), WHOOP (4.8★),
Google Health (ex-Fitbit), Apple Health & Fitness, Garmin Connect, Strava,
MyFitnessPal, plus UX award winners and published case studies.

1. **One score that interprets itself.** The most-loved apps close the "now what?"
   gap for you. WHOOP's Recovery ring and Oura's Readiness give a colour, a number
   and one plain sentence; 300+ App Store reviews of Apple Health keep repeating
   "I have all this data but I don't know what it means." The Today screen opens
   with a check-in or score and a one-line reading - not a chart.
2. **Layers: glance -> focus -> explore.** Oura's award-winning framework
   (at-a-glance rings/bars -> focused metric views -> interactive charts) and the
   Apple Health redesign (daily summary -> personal baselines -> weekly recap).
   Jarvis: Today glanceable -> card detail -> Trends, each one tap deeper.
   "Designing for moments, not metrics."
3. **Colour as meaning, tuned to the person.** Semantic hues per domain (Oura's
   teal/indigo/amber), thresholds against **your** baseline ("within your range"),
   never population averages. Colour appears only when it carries information -
   restraint over alarmism; the LabViz award win was specifically about moving
   away from red/green good/bad semaphore.
4. **Five-second design.** ~70% of tracker interactions are sub-5-second glances.
   Home ≈ 60% the day's state, 40% the next action; large hero numbers with quiet
   labels; the ring sweeps and the number counts up together (reduced-motion
   respected) as a satisfying reveal.
5. **Forgiving by default.** Case studies agree: "failed" days and red warnings
   cause deletion. Forgiving streaks, rest-day states and recovery coaching beat
   guilt - gently suggesting a 10-minute walk after two skipped days lifted return
   rates by 31% in one project. Rings celebrate consistency; they never punish.
6. **Friction is the enemy.** Quick-log bottom sheets for one-handed entry; smart
   defaults (last night's portion, the usual bedtime); oversized targets (56px+)
   and gesture adjusters for sweaty hands; a five-second undo; 60-second onboarding
   that ends with a first log, not a form.
7. **Tell me what to do next.** The 2026 differentiator: WHOOP's strain target and
   Google's Coach feed answer "what now?" on the first screen. Jarvis is already a
   coach - the Health tab should ask it ("given your sleep, a walk beats a hard
   workout today"), grounded in the user's own data, never a black box.
8. **Close the loop (journal -> insight).** WHOOP's Journal and Oura's Tags turn
   logged behaviours into personal cause-and-effect ("reading before bed -> +8%
   recovery"). Jarvis's check-ins can do the same locally: sleep vs. late meals,
   steps vs. bedtime.
9. **Personal first, weekly second.** Personal baselines over averages; a weekly
   recap that spots one trend and suggests one small action; a monthly story card.
10. **Family and friends, kindly.** Achievement beats competition (case-study
    finding); family/partner streaks with a shared stake motivate; cheers for kids;
    leaderboards opt-in and never about weight.
11. **Customizable, but composed.** Pinnable/reorderable cards (Google Health) -
    yet a small, deliberate set: every card earns its place, empty ones hide, so
    the tab never reads like a spreadsheet.
12. **Accessible and calm.** WCAG contrast, font scaling, screen-reader labels on
    rings and charts, dark-first canvas (Oura's near-black), restrained typography
    (hero number, small caps labels), privacy explained in plain language. The
    top-rated health apps win on "easy to read, simple to operate", not feature
    volume.

## Ties into the rest of Jarvis

- **Recipes** - planned meals log into the day; the shopping list knows what is
  planned; `#level-1/2/3` recipes make "what can a 12-year-old cook tonight?"
  answerable in chat.
- **Chat** - Jarvis is the coach: "how much protein is left today?", "plan a lighter
  dinner", "did we hit the step challenge?" - grounded in the user's own data.
- **Calendar** - workout plans and challenges get real slots; sleep/bedtime reminders
  reuse the reminder pipeline.
- **Dashboard & widgets** - a today card (steps, readiness, next meal) for the
  dashboard and the Android home screen.
- **Family hub** - challenges, cheers and shared goals live where the family already is.

## Food data sources (decided 2026-10-22)

Nutrition today is live OpenFoodFacts only: one source, rate-limited (10 searches/min,
15 product reads/min per IP) and weak on generic whole foods. The decided shape is
**two sources, one door**, from the 2026-10-22 comparison research (12 candidates):

| Source | Shape | Licence / cost | Local use | Verdict |
| --- | --- | --- | --- | --- |
| USDA FDC non-branded | 13,620 foods (measured), 22,046 FNDDS portion weights | CC0 public domain | bulk zips allowed | **mirror: the seed** |
| USDA FDC Branded | 433,916 products | CC0 | allowed | skip (OFF covers brands) |
| Open Food Facts | 4.83M products, barcodes | ODbL/DbCL, free | dumps + caching encouraged | **live search + barcode, permanent cache** |
| Food.com dataset | 522k recipes + nutrition | CC0 | allowed | **recipe corpus** (see [RECIPES.md](RECIPES.md)) |
| TheMealDB | 793 meals, no nutrition | dev key, attribution | cacheable | parser test set only |
| Nutritionix | 1.27M items | $499/mo | caching prohibited | reject |
| Edamam | per-ingredient analysis | $14-$299/mo | 4-macro cap, delete on cancel | reject |
| FatSecret | food + diary | free 5k calls/day | 24 h / IDs only; bans private-network apps | reject |
| Spoonacular | recipes + ingredients | $29-$149/mo | 1 h cache cap | reject |
| API Ninjas (CalorieNinjas) | nutrition | $99/mo for storage | no caching below Business | reject |
| CNF / CoFID / AFCD | national food tables | OGL / CC BY | allowed | optional, later |

How it lands:

- `scripts/build_fdc_seed.py` downloads the three bulk archives (~14 MB zipped),
  verifies them, imports a read-only SQLite seed at `/data/fdc-seed.db` (beside
  `health.db` on the existing `./data/health` mount), asserts the known counts
  (395 / 7,793 / 5,432) and writes a `meta` table with release, source URLs,
  licence and build time. FTS5 over names; the NDB number / FNDDS food code are
  the stable keys (FDC_ID churns on every record change). Missing nutrients stay
  NULL - rendered "not reported", never zero.
- `/food/search` serves seed hits first (each with household portions, e.g.
  "1 cup, chopped" -> grams) then appends OpenFoodFacts results once per
  submitted query; every result carries `source` (`usda_fdc` | `openfoodfacts`)
  and the response says whether the seed is present. Seed missing -> OFF only,
  one log line, no error; OFF down -> the seed still answers.
- Barcodes: check the service's own permanent per-product cache, else read the
  OFF product endpoint (still v2 there: it normalizes `*_100g` values and keeps
  `serving_quantity`, which the v3 payload drops), then cache forever. OFF and
  USDA rows are never mixed in one record. Unknown barcodes arrive as HTTP 200
  with `status: 0` - the body decides, not the status.
- Attribution "Contains data from Open Food Facts, ODbL" (and USDA FDC, public
  domain) lives in the nutrition About surface.

Self-hosting all of Open Food Facts (Product Opener: 8 GB RAM / 6 cores in its
own dev guide, 16 GB dumps) is out for a family box; the per-product cache plus
live search is the ecosystem-standard pattern.

## Phases

### Phase 0 - decisions

- [x] Confirm profiles: one per family member; age, height, sex, weight and activity are optional; kid mode is explicit.
- [x] Decide data sources: an open, source-tagged ingestion API now (manual, Health Connect, watches, scales), with manual logging always available. No device is required.
- [x] Decide the first slice: all of the dependency-ordered core - profiles, sleep, readiness and nutrition - while reusing the existing activity stack.

### Phase 1 - people and profiles

- [x] Health profile per user (age, height, sex, activity level, goal, units), stored in the health service; kid mode flags.
- [x] Health settings page: turn metrics on/off, family sharing toggles. **Cards on your Health page**
  (Health -> Health) switches each card on or off: readiness, check-in, sleep, food, water, steps,
  active minutes, streaks, weekly digest, family challenge, cheers, lessons, coach, what you do in
  Jarvis and fasting
  (`services/health/preferences.py`, kept in `HealthPreferences` so an existing database needs no
  migration; `PUT /profile` takes a partial `metrics` map, `GET /profile` returns every switch
  resolved plus the catalogue). Off hides the card on the person's own screens and keeps the chat
  coach off the subject; data and family grants are untouched. Fasting starts off and is adults
  only: a profile in kid mode or under 18 cannot turn it on and always reads it as off.

### Phase 2 - data in

- [ ] Health Connect import on Android (steps already sync; add sleep sessions, heart rate/HRV, weight and workouts) with a native bridge.
  **Built 2026-10-24, not yet confirmed on a phone** (box stays open until it is).
  - **Control:** Health -> Health -> *Health Connect* (`HealthConnectCard`, Android only): Connect asks
    Health Connect for read access to sleep, resting heart rate, HRV, weight, exercise and distance,
    plus *read in background* where the phone offers it; *Sync now*, *Choose what to share* (Health
    Connect's own screen) and *Disconnect* (stops the import and revokes access; imported readings
    stay and can be deleted like any other). Missing or outdated Health Connect offers the install.
  - **Native:** `HealthConnectPlugin` (Capacitor, mirrors StepCounter/PhoneUsage), `HealthConnectReader`
    (the only Kotlin file: Health Connect's client is a coroutine API; connect-client 1.1.0, gated to
    Android 9+ with `tools:overrideLibrary` because the app's minSdk is 24), `HealthConnectSync` (one
    run), `HealthConnectSyncWorker` (WorkManager, hourly, network required) and
    `HealthPrivacyActivity` (the privacy text Health Connect insists on before it shows its sheet).
  - **Mapping** (`HealthConnectMapping`, pure, JVM-tested in `HealthConnectMappingTest`): every
    payload carries `source: health_connect` and `external_id` `hc:<kind>:<record id>`. Sleep sessions
    -> `POST /api/health/sleep` (night = the local day it ended; with stages, duration = time asleep
    and efficiency = asleep / in bed, stage minutes kept; without stages the whole session and no
    efficiency). Resting HR (bpm), HRV RMSSD (ms) and weight (kg) -> `POST /api/health/metrics`,
    with the store's bounds applied on the phone so one odd reading cannot fail a batch. Walks
    (incl. hiking), runs (incl. treadmill) and rides (incl. stationary) -> the new
    `POST /api/geo/workouts/import` (geo owns workouts), with Health Connect's de-duplicated distance
    total for the session. Raw heart-rate series are not imported (the store has resting HR, not a
    heart-rate series); other exercise types (swims, strength, yoga) are counted and reported as
    "a kind Fitness does not list yet", not filed under a wrong name.
  - **No double counting:** steps are never read (the pedometer posts them). Geo's import
    (`services/geo/workout_import.py`) is idempotent per user/source/external id, refuses an
    unknown type with a reason, never sets steps, and skips a session that overlaps a workout geo
    already has from another source (the same walk tracked by Jarvis's GPS and a watch), using the
    overlap rule automatic detection already uses (`auto_workouts.overlaps`). Imported sessions
    land in geo's own workout store (`geo:workout:{id}` and the per-user/all indexes) in the same
    record shape as a stopped workout, so Fitness, achievements and the feed read them unchanged.
    Sleep from Health Connect ranks above a hand log and the device-use estimate (`_sleep_rank`).
  - **Incremental:** the first sync reads 30 days; later ones re-read from 48 h before the last good
    sync (late watch uploads), and the server's `external_id` replay answers the overlap as
    duplicates. Only a complete read moves the cursor; a 4xx on one payload is counted as
    `rejected` and skipped, anything else retries later. Runs hourly in the background when
    *read in background* is granted, otherwise on each app open (at most every 15 min) and on
    *Sync now*. The card shows the last sync, what it added and why a run did not happen.
  - **Whose data:** the account that connected owns the import; when someone else is signed in on
    the phone the sync posts nothing (`different_account`).
  - **Known limits:** an edit made later in Health Connect to an already-imported record is not
    re-sent (same id, answered as a duplicate); records older than 30 days before connecting are
    not read (Health Connect's history permission is not requested).
  - **Check on a real phone** (Android 14+ with Health Connect built in, and one Android 9-13 phone
    with the Health Connect app): Connect shows Health Connect's sheet listing the six data types
    (and background reading on 14+); its "privacy policy" link opens the Jarvis text; after
    granting, Health -> Sleep shows last night from the watch and Health -> Today shows resting HR /
    weight with source `health_connect`; a watch walk appears on Fitness once, and a walk also
    recorded with Jarvis's GPS is not duplicated; *Sync now* twice reports "nothing new"; with the
    app closed for over an hour, a new watch reading arrives (background permission granted) or
    the card says it is waiting for the app; Disconnect removes Jarvis from Health Connect's app
    permissions; signing in as another account on the phone posts nothing for them.
- [x] Manual logs for sleep hours/quality, weight, resting heart rate and water. Workouts remain on Fitness/geo.
  Saved nights can be corrected in place (`PUT /sleep/{id}`, the pencil on Sleep -> Recent nights).
- [x] Sleep estimated from device use. Each phone or tablet running Jarvis reports the stretches
  its screen was in use between 18:00 and noon (`PhoneUsage.getNight`, native `NightUse`; times
  only, no app names; needs the APK after 437) to `POST /api/usage/night` with its registered device key;
  telemetry keeps them per device (`tel:night:{device}`, 14 nights). `GET
  /api/health/sleep/estimate?night=` joins the devices **assigned to the person** (identity's
  companion devices with that owner, so an admin can assign a tablet to a child) and takes the
  longest stretch with every screen off as the night; a short check inside it (≤ 10 min, quiet
  again after) is a wake-up, not the end (`services/common/sleep_estimate.py`). Sleep -> "Estimate
  from my devices" fills bedtime and wake time to correct before saving: saved untouched it is
  stored as `usage_estimate` (below a hand log, which is below a wearable); changed, it is a hand
  log. Too little data returns nothing rather than a guess.
- [x] A health store the gateway can read per user, with every reading carrying its source.

### Phase 3 - scores and targets

- [x] Sleep score from duration + interruptions (or manual quality), with confidence and missing-signal notes.
- [x] Readiness from resting HR/sleep when available, else the morning check-in. Recent activity is not yet included.
- [x] Weekly cardio target and Active-Zone-like minutes from step/heart-rate data. `ActiveMinutesCard`
  on Health -> Today rings the Monday-Sunday week against the profile's weekly active minutes (no
  target: the minutes only, and a prompt naming the guidelines rather than assuming one), with a bar
  per day. The gateway composes `GET /api/health/active-minutes?day=` from geo (hourly steps,
  workouts) and the health store (`heart_rate` readings, a new metric, and device
  `active_minutes`) through the pure `services/common/active_minutes.py`: a device's own daily
  total wins its day; otherwise each hour counts the largest of heart-rate zone minutes (64-76 % of
  220 − age once, 77 %+ twice; no birth year, no heart-rate minutes, said so), workout minutes in
  that hour, and brisk-walking minutes (steps beyond 1,000 in the hour at 100 a minute, labelled an
  estimate). Overlapping step devices take the highest, never a sum. A day with nothing recorded is
  missing, not zero; geo being down is named in `unavailable`.

### Phase 4 - nutrition logging

- [x] Recipe-first logging: a cooked planned meal logs its per-serving macros with a portion picker.
  **Log to Health** on an open recipe (Recipes page) and **Log tonight's dinner** on today's row of
  the week plan open `LogRecipeSheet`: portion ½ / 1 / 1½ / 2, meal (dinner by default), the
  portion's calories and macros, then one tap posts a `FoodEntry` with the note's per-serving
  values, `servings` as the multiplier, `recipe_path` set, brand `Family recipe` and source
  `recipe`. The values are read from the note's `## Nutrition` line as `scripts/import_recipes.py`
  writes it (`src/lib/recipeNutrition.ts`, pure and tested): calories, protein, carbs and fat must
  all be stated (fiber, sugar and sodium are kept when present). A note with no nutrition, or one
  missing any of the four, says so and offers manual entry instead (logged as source `manual`,
  still linked to the recipe). Entries show in the Nutrition day like any other.
- [x] Quick add: USDA seed search (generic foods, household portions), OpenFoodFacts search, cached barcode lookup and manual entry.
- [x] Photo and voice logging on the web, both as editable drafts that are never saved by
  themselves. **Photo** (Nutrition -> Add -> Photo) reads a nutrition label: the picture goes through
  the same vision OCR as workspaces and Raven (execution `/execute/ocr`, which now also takes inline
  `image_base64` through a temp file it always removes; gateway `POST /api/health/food/photo`, 8 MB
  cap), and `services/common/nutrition_label.py` reads only the printed numbers (calories, fat,
  carbs, protein, fiber, sugars, sodium, serving size; "total" forms win over saturated fat or
  added sugars). They fill the By hand form with the raw transcription beside it; what the label
  did not print stays empty and is named; a per-100 g label says to set the servings. Saved as
  source `photo`. A plate of food is not guessed at: no label, no numbers. **Voice** (Add -> Voice)
  records through the shared `useAudioRecorder` hook (also the chat composer's), transcribes with
  the assistant's `/api/stt/transcribe`, keeps the transcript editable, splits it into foods and
  spoken counts (`src/lib/voiceFood.ts`: "two eggs and a slice of toast" -> eggs ×2, toast ×1),
  looks each up in the food search and shows a draft row per food - match, portion and servings
  all changeable, any row droppable - and logs only on "Log N foods" (source `voice`). Both
  scale portions through the one `src/lib/foodEntry.ts` the search add uses. On the phone the
  photo input (`accept="image/*" capture`) opens the camera through Capacitor's WebView (the
  app holds `CAMERA` and a `FileProvider`), so no native work is needed.
- [x] Food data depth: the read-only USDA seed is mirrored on the server (13,620 foods, per-100 g plus portions like "1 cup, chopped" = 91 g) and searched before OpenFoodFacts; barcode results are cached permanently. The seed is optional at runtime (`FDC_SEED_PATH`): absent -> OFF-only, one log line, never an error.
- [x] Water tracking.
- [x] Fasting window indicator (adults only, off until switched on in Cards). The person starts a
  fast (now, or at a time earlier today/last night) with an optional 12/14/16 h or any 8-24 h
  target and ends it; nothing is inferred from food logs, whose times are when they were typed.
  `FastingCard` on Health -> Today shows the elapsed time, the time left to the target and the
  last week's fasts, with neutral copy. `GET /fasting`, `POST /fasting/start`, `POST
  /fasting/stop`, `DELETE /fasting/{id}` (`services/health/fasting.py`, `FastingSession`;
  gateway `/api/health/fasting...`). A profile in kid mode or under 18 gets `allowed: false` and 403s.
- [x] Fasting in the Christian tradition. A fast has a kind from `services/health/fasting_traditions.py`
  (Wednesday & Friday station fast until the ninth hour, fast until evening, xerophagy, the Paschal
  forty hours, Great Lent, the Nativity fast, Ember days, before baptism, before Communion, a fast of
  intercession, the Daniel fast, or a window of one's own), each with its rule and cited sources
  (Didache, Hermas, Irenaeus via Eusebius, Nicaea, Leo, Augustine, ...). The kind sets a planned end
  (`ends_at`: a time of day, a window up to 72 h, or a season of days up to 50); the card counts down
  to it every second in the device's own time. `GET /fasting/traditions` serves the kinds and the
  guide shown under a fast: today's verse, why the Church fasts, the heart of the fast, the
  psalms, the Fathers (paraphrased, cited), the hours of prayer and practical helps, plus books from
  the library tagged `fasting` (`GET /api/resources?topic=fasting`, see CALIBRE_LIBRARY.md).
  `fasting_notices.py`: on start and end, everyone the fast is shared with (scope `fasting`) is asked
  to pray, with a verse (and the intention, if given); while it runs the person is reminded at the
  third, sixth and ninth hours and told when it is complete. Both can be turned off per fast.

### Phase 5 - budget and day view

- [x] Calorie range for adults (Mifflin-St Jeor with optional gentle deficit); guidance ranges for kids - never deficits.
- [x] Day view: eaten vs range, protein/carbs/fat, per-meal breakdown, density colours.
- [x] Weekly digest card: averages, best night's sleep, what changed. `GET /weekly?end=` in the
  health service (`services/health/weekly.py`, gateway `/api/health/weekly`) composes the seven
  days ending on `end` against the seven before: sleep minutes and score, calories, water,
  check-in energy and mood. Averages cover only the days with a value (a day with nothing logged
  is missing, never zero); a change is named only past a threshold (15 min sleep, 5 score points,
  150 kcal, 250 ml, half a point of energy or mood); calories are left out in kid mode. The card
  (`WeeklyDigestCard`) sits on Health -> Today.

### Phase 6 - habits and coaching

- [x] Micro-lessons: a small library (nutrition basics, sleep, movement, stress) shown one card at a time.
  `src/lib/healthLessons.ts` holds 24 reviewed cards across food, sleep, movement, calm and water,
  each ending with one small thing to try today. Every card is written for the whole family: nothing
  about calories, weight or dieting and no food called bad (a test enforces the wording), labelled
  general ideas rather than medical advice. `MicroLessonCard` on Health -> Today shows the card of
  the day (the same for everyone on a day, so the family can talk about it) with arrows through the
  rest.
- [x] Chat coach grounded in the user's health data; gentle weekly goal setting; reminders for bedtime, water and movement breaks.
  **Chat:** before any model, Jarvis chat answers a first-person question about sleep ("how did I
  sleep?"), food ("how much protein is left?"), water, readiness, the week ("how was my week?") or
  this week's goals from the caller's own `/summary`, `/weekly` and `/goals` only
  (`services/common/health_coach.py`, gateway `_health_coach_answer`, after the guardian recap so
  "how was Emma's week?" still goes to a parent's recap). Nothing logged is said plainly, never
  guessed; kid mode gets what was logged and protein, never calories; a topic whose card is
  switched off, or the coach switched off, falls through to the ordinary chat.
  **Goals:** `HealthGoal` (`services/health/goals.py`; `GET/POST /goals`, `DELETE /goals/{id}`,
  gateway `/api/health/goals...`) holds at most two of the person's own goals a week, of the
  challenge kinds the store measures itself (`challenges.STORE_KINDS`: water goal days, sleep goal
  nights, cook nights; step goal days are scored from geo by the gateway, so they are a challenge
  kind but not a personal goal), with progress computed from their logs on every read. The suggestion is one small step: last week's
  count plus one, for the kind with the most room. **Reminders:** bedtime, water and movement-break
  reminders are ordinary daily reminders in the timers pipeline (`/api/communication/timers`,
  recurrence `daily`, opening the Health page), so they ring wherever reminders already do; the person
  picks each time, nothing is preset. All three sit on `CoachCard` (Health -> Today) with the chat
  examples.

### Phase 7 - family

- [x] Weekly family challenge with a leaderboard. The kinds are the ones the health store can
  measure honestly from what people log: **water goal days** (water logged reaches the member's
  water goal), **sleep goal nights** (logged sleep reaches their sleep need) and **cook nights**
  (a dinner logged from a family recipe, i.e. a `FoodEntry` with `meal=dinner` and a
  `recipe_path`), plus **step goal days** (the member's daily steps reach their own daily step
  goal). Steps stay in geo: the health service lists a step challenge's members (each marked
  `unavailable` until scored) and the gateway reads each member's `GET /steps` daily totals and
  goal from geo through `_geo_get`, the internal read the active-minutes week already uses, then
  scores and ranks them with the same rules (`challenges.step_progress`, `leaderboard`). A day geo
  has no steps for is missing, not zero; a member geo cannot answer for (geo down, no Redis, or a
  week older than geo's 30-day read) stays `unavailable` and the card says "not available right
  now" instead of showing zero days. Only the days that reached the goal are shown, never step
  counts; joining is the member's own choice, as for the other kinds. **Veg servings are not a
  kind, on purpose:** a logged food keeps no link to a food category - a USDA seed food is saved by
  name, grams and nutrients only (the seed's `category` column is never copied onto the
  `FoodEntry`), and OpenFoodFacts, recipe and hand-typed entries have no category at all - so a
  veg count would have to guess from food names. It needs the seed key or category stored on new
  entries first, and even then only seed-logged foods could count. A challenge runs Monday-Sunday, one per kind per week, with a target of 1-7 days
  (`FamilyChallenge`, `ChallengeMember`; pure rules in `services/health/challenges.py`). Only an
  adult starts one: the gateway asks Identity whether the caller's family role is a minor's
  (`X-User-Is-Minor`; Identity unreachable counts as a minor) and the health service also refuses
  a profile in kid mode or under 18; admins may always. Anyone joins or leaves; the starter (or an
  admin) can end it. Progress is computed on every read from members' own logs - a day with
  nothing logged is not counted - and a member with no goal of their own is measured against the
  guideline goal, labelled as such. No kind involves calories or weight. Routes: `GET/POST
  /challenges`, `POST/DELETE /challenges/{id}/join`, `DELETE /challenges/{id}` (gateway
  `/api/health/challenges...`). `FamilyChallengeCard` on Health -> Today shows the standings, Join/
  Leave, the start form for adults, and **Share to chat** through the same `ShareToChatSheet` the
  recipes use (`🏆 Family challenge: ...` with the ranked standings).
- [x] Cheers/kudos on a family member's day; share a health card to chat. **Cheers**
  (`services/health/cheers.py`, `Cheer`; `GET/POST /cheers`, gateway `/api/health/cheers`) come
  from a fixed set (👏 Well done, 💪 Keep going, ⭐ Proud of you, 😴 Rest well, 🥕 Good eating),
  never free text, so they are kind between any two members, children included. You may cheer
  someone who shares a health scope with you or is in one of this week's challenges with you; once
  per kind per person per day. The gateway sends the person one `health` notice ("Mom cheered your
  day"). A cheer reveals nothing about the day. `CheersCard` on Health -> Today lists today's cheers
  and the buttons, and hides when there is nobody to cheer. **Share my day** on Today opens the
  same `ShareToChatSheet` the recipes and challenge use, with sleep, steps, water and energy from
  the cards the person has on (`src/lib/healthShare.ts`) - never calories, weight or cycle data,
  since a family chat includes the kids.

### Phase 8 - integrations everywhere

- [x] Dashboard widget (today card). **Health today** (`health_today`, `HealthTodayWidget`) shows
  readiness, last night, water, food (kid mode: what was logged, never calories), the week's
  active minutes and tonight's planned dinner from the week plan, each only when its card is
  switched on, from the same queries as the Health page; a tap opens the hub. It never reads
  steps, so the existing Health (`health_activity`) widget stays the dashboard's one step card
  (`dashboardHealthWidgets.test.ts` still enforces a single step reader). Registered in the UI and
  identity's `WIDGET_DEFAULT_SIZES`; not in `CHILD_WIDGETS`, so a child's starting board is
  unchanged and they can add it themselves.
- [ ] Android home-screen widget (today card). **Built 2026-10-24, not yet confirmed on a phone.**
  *Health today* (`HealthTodayWidget`, 3×2, resizable) shows four tiles -
  steps (geo, against the goal), readiness, last night's sleep score with its length, and water
  in the profile's units (fl oz for imperial, litres otherwise) - from the same reads the Today tab
  uses (`/api/geo/steps?days=1`, `/api/health/summary`), with the signed-in person's own key the
  way the other widgets read it (TokenBridge -> `WidgetApi`). A missing reading prints a dash and
  why ("Check in", "Not logged", "None logged"), never a zero; one failed read leaves the other
  tiles intact. No calories, so a child's home screen never shows one. A tap opens Health
  (`/fitness`); the refresh button and the shared widget tick update it, and a Health Connect sync
  refreshes it. Captions are pure and JVM-tested (`HealthTodayFormat`, `HealthTodayFormatTest`).
  **Check on a real phone:** add *Health today* from the widget picker; signed out it says "Sign in
  to Jarvis OS"; signed in the four tiles match Health -> Today (log water and press refresh: the
  water tile changes); at 3×2 and at the smallest resize nothing is cut off; a tap opens Health.
- [x] Recipes: plan <-> log <-> shopping list round trip; Calendar: workouts. **Log tonight's dinner**
  from the week plan now offers "Tick {day} cooked in the week plan" (on by default): after the
  log is saved, the plan note is re-read and that day ticked only when its dinner is still that
  recipe, so an unsaved edit is never written (`src/lib/mealPlanStore.ts`, now the one reader and
  writer of `Recipes/Meal plan.md` for Recipes, Health and the dashboard). **Build shopping list**
  leaves out dinners already cooked, so log -> plan -> list closes the loop. **Plan a workout** on the
  Active minutes card puts "🏃 Run - 30 min" at a chosen day and time on the person's calendar
  through the same add the Calendar page uses (`src/lib/workoutPlan.ts`).
- [x] Family hub entry point: the existing Health nav item now opens the hub.

### Phase 9 - tests, docs, deploy

- [x] Pure tests: BMR/budget maths, scores, portion scaling, density mapping and water.
- [x] Streaks, forgiving by design (the rule in `services/common/streaks.py`, which geo's strict
  `longest_goal_streak` and the Monday week helper now share; habits in `services/health/streaks.py`; `GET /streaks?day=`, gateway
  `/api/health/streaks`): **Showing up** (any food, water, sleep or check-in log), **Morning
  check-in**, **Water goal** (against the person's own goal only; no goal, no streak and the card
  says what to set) and **Sleep logged**. One missed day in any seven is a rest day that keeps a
  streak (it bridges, never counts); two misses in a week end it; today never breaks a streak while
  it is still today. The best run of the last 90 days is kept. `StreaksCard` on Health -> Today
  never calls a day failed (`services/common/tests/test_streaks.py`, `StreaksCard.test.tsx`).
- [x] UI tests: log a meal (search + manual), day view, check-in, water and cycle opt-in/log/share. Challenge standings, join, start and share are tested (`FamilyChallengeCard.test.tsx`, `services/health/tests/test_challenges.py`, `services/gateway/tests/test_health_challenges_gateway.py`, `services/gateway/tests/test_health_step_challenge_gateway.py`).
- [x] Kid-mode UI hiding: with kid mode on, Today's food card and the Nutrition day show what was
  logged (and the macros) but no calorie number, range, progress bar, per-food calories or density
  colour; the profile hides weight and the "lose" goal; fasting is off; a kid-mode viewer of a
  shared food day gets "food logged" without a number. Tested in `src/test/HealthHub.test.tsx`.
- [x] **Kid mode is forced on for every minor** (decided 2026-10-24). The gateway sends
  `X-User-Is-Minor` (the family role, from Identity; cached five minutes, an outage is not cached)
  on every health call; a `true` stores `kid_mode` on the profile and the profile reports
  `kid_mode_locked`, as does a birth year under 18. The profile's switch shows on and disabled
  ("Always on for anyone under 18."); a save cannot turn it off. `unknown` never changes a saved
  choice. Tests: `services/health/tests/test_kid_mode_forced.py`,
  `services/gateway/tests/test_health_challenges_gateway.py`, `HealthProfilePanel.test.tsx`.
- [x] `npm run typecheck`, `npm run lint`, full UI suite (191 files / 1538 tests), `npm run build`, backend health tests (108), identity family-role tests and docs.
- [x] Deploy `health gateway ui`, then verify `/health/ready`, the version endpoint and an authenticated `/api/health/profile` (health live since `d766a19f`).

### Phase 10 - digital wellbeing (planned 2026-10-23)

- [x] Phone usage on Android: the built `PhoneUsagePlugin` (mirroring `StepCounterPlugin`) reads
      `UsageStatsManager` - the first brick is in (daily total, first and last use, session
      count land on the profile via the Usage Access permission, which the member grants once
      in Android Settings). Per-app foreground time for the day now follows on the same engine:
      `getToday()` also returns the top twenty apps by foreground time, merged per package in
      telemetry (`tel:usage:{user}` day records carry an `apps` array), posted by
      `PhoneUsageSync` every five minutes. The top-apps view itself lands on the parents'
      surface (step 7).
      Android-only: the card hides everywhere else, exactly like the steps sensor.
- [x] Ingestion mirrors the steps pipeline: the phone owns the day arithmetic, uploads batched,
      idempotent payloads (`source: phone`), coalesced - stored per user, every reading source-tagged.
      Phone usage (`PhoneUsageSync`, 5-min) and per-app foreground time land this way; media
      sessions, calls and SMS reuse the activity pipeline.
- [x] Digital wellbeing card in the hub (`DigitalWellbeingCard`, Health -> Today): first use, last
      use, total screen time, sessions, the top five apps by foreground time and a seven-day bar.
      An adult sees their own; a parent switches to each child; a minor sees no card. A per-session
      timeline needs the phone to report sessions (it reports first/last use and a count today).
- [x] Jarvis itself: log feature events from the web bundle (chat, recipes, notes, timers, games,
      verses) - no permission needed - and show what each person does most inside Jarvis.
      **Built 2026-10-25:** the bundle's route beacon already records a light page view per visit
      (and the recorders add plays, wins and chapters); `services/common/jarvis_use.py` turns a
      person's own feed into a small summary - the in-app features they use most over 7 or 30 days -
      grouping media (music/video/podcasts), Bible, games, recipes, notes, calendar, family, health,
      map, remote and settings, and leaving the phone's own collection (calls, texts, sites) out
      because those are the parents'. `GET /api/telemetry/use/{user}` returns the aggregate and
      `GET /api/activity/use` returns the caller's own, resolved here so no one can ask for anyone
      else's; only the derived counts leave, never the raw stream. `JarvisUseCard` (Health -> Today,
      the `jarvis_use` switch) shows it with an explicit empty state. Tests:
      `services/common/tests/test_jarvis_use.py`,
      `services/telemetry/tests/test_telemetry_activity.py`,
      `services/gateway/tests/test_usage_proxy.py`,
      `services/ui/src/components/health/JarvisUseCard.test.tsx`.
- [x] Visibility follows Phase 11's rule, enforced on the server: identity's
      `may_view_raw_data` (`GET /api/internal/may-view-raw`) opens a minor's usage to an admin,
      the father and the linked mother (any mother when none is linked) and to no one else, an
      adult's to themselves; `GET /api/usage/{user}` answers 403 otherwise (any signed-in member
      could read anyone's before). **An adult's opt-in `digital` family scope is built (2026-10-25):**
      a grown member picks "Phone use" under Family sharing on their own Health page
      (`HealthProfilePanel`); the health service stores only the grant (`ShareIn` accepts `digital`,
      `/family` projects `{"digital": {"shared": true}}`, and a minor is refused with 422 since a
      child's digital wellbeing is the parents'), and the gateway fills the day's screen time in from
      telemetry for that owner, saying so plainly when the phone reported nothing (null) or the read
      failed (`available: false`) - never a zero. The viewer sees it on Health -> Today's "Shared with
      you" (`SharedWithYouCard`). Tests: `services/health/tests/test_api.py::TestSharingAndExport`,
      `services/gateway/tests/test_health_hub_gateway.py`,
      `services/ui/src/components/health/SharedWithYouCard.test.tsx`.

### Phase 11 - family guardianship and discipleship (full parity with the parental-control suites; planned 2026-10-23)

The whole feature set of the parental-control apps - **surveillance included** - kept on our
own server: no cloud account, no subscription, nothing leaves the house. On top of the
watching sits a discipleship layer those apps do not have (prayer grounded in real life, a
voice for the quiet ones): the goal is not just knowing what a child does but guiding and
praying for them well. Our Android app is sideloaded, so calls, SMS, media sessions and
usage stats are all ours to read - the mechanisms Qustodio gets from its sideloaded APK,
without Play-policy limits.

**The focus is the digital profile.** Everything below collects from the mobile devices
first and lands in one living per-person profile - what they listen to, play, watch and
browse, when and for how long, and the patterns across a week. Jarvis then reads that
profile to make recommendations and give positive, Biblical direction (music first: an
artist whose lyrics are not appropriate becomes a Christian artist with a similar style;
video themes get the same treatment - redeemed or redirected).
The guarding mechanics are the collection substrate; the profile and the guidance are the
point.

### Collection

- [x] **The digital profile (the point of all of it).** Every signal below - device usage,
      music, media sessions, calls and SMS, web, in-app activity - lands on one per-person
      profile: a living picture of what they listen to, play, watch and browse, when and for
      how long, and the week's patterns. This is the data model Jarvis reads for
      recommendations and for the discipleship surfaces further down.
      **Built as one per-person set of stores, not a second copy:** telemetry keeps each person's
      activity feed (`tel:activity:{user}`), phone usage by day with top apps (`tel:usage:{user}`),
      content-monitoring concerns (`tel:concerns:{user}`) and the weekly recaps
      (`tel:recap:{user}`), all keyed by the account, and `services/common/guardian_recap.py`
      assembles the week for the member page, the Sunday notice and the chat answer; the six
      recommendation lanes read the same feed. The one thing missing was the member's own slice of
      it, which is the Jarvis-use card above (2026-10-25). Deliberately no separate all-time
      "profile" endpoint: it would be a redundant surface over the same stores, against "every card
      earns its place". Tests: `services/common/tests/test_guardian_recap.py`,
      `services/telemetry/tests/test_telemetry_activity.py`,
      `services/common/tests/test_jarvis_use.py`.
- [x] **Activity feed (music, games, pages, verses).** Telemetry stores a capped per-person
      stream (`POST/GET /api/telemetry/activity`) and execution records through
      `activity.record`; trivia wins, media plays (music/video/podcast/audiobook) and app
      feature pages (the route beacon, posted from the web bundle) are wired; Bible chapter
      reads and imported devotional or study-book pages land as they open in the reader.
- [x] **Music everywhere, not just Jarvis.** Baseline: everything played through the house
      media stack (local library and `spotify://` through Music Assistant). If possible:
      each member links their Spotify account (Web API `recently-played`, opt-in) so
      listening in the Spotify app itself lands on the profile; every other music app is
      covered by the phone's media-session reader (title, artist, app package).
      **Spotify linking built (2026-10-24, needs the household's Spotify app):** each member
      links their own account, opt-in, from Accounts & Integrations (`/identity`,
      `SpotifyLinkPanel`). The gateway runs the OAuth (`POST /api/spotify/link` gives the
      authorize address with a state signed by the internal secret, ten minutes valid;
      `GET /api/spotify/callback` exchanges the code, scope `user-read-recently-played` only);
      identity keeps the tokens encrypted (`LinkedAccount`; the member sees only linked/name/last
      sync/last error, `DELETE` unlinks and deletes the tokens). Every ten minutes telemetry
      (`spotify_sync.py`) refreshes a token about to run out, reads recently played after the
      last copied play and records each as a `media` play (`source: spotify`, artist, album), so
      the profile, recap, music suggestions and content monitoring read it like any media
      session; a child's feed stays parents-only. A failure is kept on that member's link and
      shown to them; it never stops the others. **Not configured** until an admin registers an
      app at developer.spotify.com and fills `spotify_client_id`, `spotify_client_secret` and
      `spotify_redirect_uri` (the public `.../api/spotify/callback`, registered with the app); until
      then the panel says which settings are missing and nothing is read. The client secret is
      masked in settings reads from the UI, and OAuth codes are masked in request logs.
- [x] **YouTube and every external app (the phone pulls it).** First brick: a
      notification-access media-session reader on the phone pulls what YouTube
      and any other external app publishes while playing - title and creator
      where provided, tracks and artists in music apps, podcast episodes,
      browser media - and posts it to the activity feed (`feature: media`,
      `source: external`) for the family profile. Deeper metadata and per-app
      foreground time follow on the same engine.
- [x] **Device usage (Android).** First brick: daily screen time with when the day started and
      stopped (first and last use) and the session count land via the phone's Usage Access
      (`PhoneUsagePlugin` -> `POST /api/usage` -> telemetry `tel:usage:{user}`). Per-app
      foreground time now follows on the same engine (top twenty apps per day, merged per
      package, stored in the day record's `apps` array); the top-apps view lands on the
      parents' surface (step 7).
- [x] **Calls and SMS (Android).** First brick: the sideloaded app reads the call log and SMS store with runtime permissions (READ_CALL_LOG, READ_SMS) and posts each new call and message to the activity feed (`feature: calls` / `sms`), with direction, duration (calls) and body (SMS), contacts resolved best-effort. A `CommsPlugin` + `CommsSync` (5-min poll) reuses the existing activity pipeline; a timestamp cursor keeps it incremental. Content monitoring and the parents' surface follow.
- [x] **Web activity.** The on-device filter sums sites visited and blocked attempts per
      domain and posts them every five minutes to the activity feed (`feature: web`, event
      `visit` or `blocked`, counts in `detail`); parents-only like the rest of the feed.
      **Repeated-blocked-site alert built (2026-10-27):** when a child's `feature: "web"` events
      reach 5 or more blocked attempts on the same domain in a household day
      (`services/telemetry/guardian.py:_check_blocked_site`), telemetry sends a deduplicated
      `family_safety` notice (`kind: "blocked_site"`, `once: "blocked_site:{user}:{domain}:{day}"`)
      to both parents once for that domain that day.

### Guarding

- [ ] **Time budgets and routines.** One daily budget per child across their devices, bedtime
      and school weekly schedules, pause/grace, bonus time, child extension requests a parent
      grants - with Qustodio's semantics (midnight reset, "always allowed" list, lock
      navigation vs lock device).
      **4a built (server + app, 2026-10-24):** a parent sets a child's daily and weekend limits,
      bedtime and school hours, pauses the phone and adds bonus minutes; the child asks for more
      time (with a note) and both parents get a notice; a grant becomes today's bonus. The one rule
      is `services/common/screen_time.py` (midnight reset in the household `TIMEZONE`, overnight
      bedtime, weekday school hours, pause first, bonus extends only the limit, an always-allowed
      list for the dialer, messages and Jarvis - whose safety core (emergency, dialer, in-call,
      Jarvis) a parent's own list adds to but can never remove, so a customised list cannot leave a
      locked phone unable to call for help). Identity stores rules and requests
      (`ScreenRules`, `ScreenTimeRequest`; only a minor's parents may change them, the child may
      read theirs); the gateway serves `GET /api/screen-time/{user}/status` from the rules plus
      today's reported use, and sends the notices. Screens: `ScreenTimeCard` (the child, Health ->
      Today, now also showing the child's own derived 7-day weekly screen-time report - daily
      average, total, per-day breakdown and top apps from `services/common/screen_time.py:weekly_report`
      on `GET /api/screen-time/{user}/status`, built 2026-10-27) and `ScreenTimeControls` (a parent,
      under the child in the phone-use card).
      **4b enforcement on the phone (built, needs a device check)** - the Android app reads the
      status and locks everything but the always-allowed apps through the Accessibility guard's
      `TYPE_ACCESSIBILITY_OVERLAY` window (`GuardOverlay.java`, owned by `GuardService`); this
      pairs with tamper resistance below.
- [x] **Earning time and chores first (built 2026-11-04).** A parent decides what a child's
      effort is worth: "every 1,000 steps earns 5 min", "every 15 min of exercise earns 10 min",
      "each approved chore earns 10 min", and the most a day can earn (`ScreenRules.earn`:
      `steps_every`/`steps_min`, `exercise_every`/`exercise_min`, `chore_min`, `max_min`). Earned
      minutes extend the day's limit like bonus time but are spent only after the day's own limit
      and bonus; what is left **carries over day to day and starts fresh each Monday** (household
      midnight). Steps come from geo's fused daily steps, exercise from finished workouts, chores
      from the child's Skylight column.
      - **A chore earns only once a parent says it was done right.** The status sees a chore
        ticked off (in Jarvis or on the Skylight screen) and records a `ChoreCheck` (identity,
        pending); both parents get a notice with **Done right** / **Redo it** buttons (push
        callback `chore_check_decide`), and the same buttons sit in the child's chores card
        (Guardian page, member page -> Time). **Redo it** unticks the chore on Skylight so it is
        back on the child's list, and the child is told. A chore unticked before a parent looked
        stops waiting; ticked off again after a redo, it waits again.
      - **By voice or chat** (`ChoreRequest` actions `checks`, `approve`, `redo`): "what chores
        need checking?", "`<child>` did the trash right", "`<child>` needs to redo the dishes",
        "approve all of `<child>`'s chores" (`scope: all`). Children are matched by the login and
        display names identity sends with each check, so no family's names are built in. Identity
        applies the same rule as the app (only that child's parents; `POST
        /api/internal/chore-checks/{id}/decide` with `by`). A voice alone may approve, since a
        kitchen speaker is where a parent sees the chore done, but then the child's parents are
        told it was approved by voice, so a misheard or imitated voice shows; the most it can earn
        is the day's cap.
      - **Chores first** (`ScreenRules.chores_first`) locks the phone (reason `chores`) while any
        of today's chores is not ticked off; it lifts as soon as the last is ticked (a parent's
        OK is about the minutes, not the lock, so a parent who is busy does not keep the phone
        locked). Calls, texts and Jarvis still work, so the child can tick chores off in Jarvis.
        Pause, bedtime and school come first; time a parent gives opens it, and the phone warns a
        minute before it returns. When the chore chart cannot be read the phone is not locked for it.
      - The rule is `services/common/screen_time.py` (`earned`, `carried_over`, the `chores`
        lock); the gateway's status gathers the week (`_earning_week`, today's chores cached
        30 s and cleared on a tick or an answer) and returns `earned_min`, `earned` (per source),
        `banked_min`, `chores_left` and `chores_waiting`. Routes: `GET /api/screen-time/chore-checks`,
        `POST /api/screen-time/chore-checks/{id}` `{approve}`. Screens: `EarnTimeControls` (a
        parent), `ChoresCard` (approvals), `ScreenTimeCard` (the child: earned today, saved from
        earlier this week, chores waiting, how to earn more); the Android lock says "Chores first".
- [x] **App control.** Block apps, per-app daily limits, install approvals, per-permission
      gating; Accessibility-service enforcement on the device with a one-minute grace warning
      before a block lands.
      **Blocking and per-app limits built (2026-10-24, needs the APK after 437):** a parent
      switches an app off or gives it its own daily minutes from the apps the child's phone
      reported this week (`AppControls`, under the child's screen-time controls; rules
      `blocked_apps` / `app_limits` in identity's `ScreenRules`). `screen_time.apps_state` turns
      today's per-app foreground time into `blocked_apps` and `app_minutes_left` on the status;
      always-allowed apps are never blocked. The guard closes a blocked app (`GuardRules`
      `BLOCK_APP`) with "That app is off for now" while the rest of the phone works, and the
      child's card shows minutes left per limited app.
      **"Ask a parent to unblock" on a blocked app built (2026-10-27):** both the Android
      blocked-app cover (`GuardScreenView` `MODE_APP` -> "Ask a parent to unblock") and the web
      `ScreenTimeCard` (`ask-unblock-*`) let a child ask a parent to unblock a switched-off or
      time-exhausted app (`POST /api/guard/requests` with `kind: "app_unblock"` and an optional
      note). Parents can approve for an hour (`rules.app_allow_until: {pkg: ISO}`, respected by
      `screen_time.active_app_allow`) or always (removing the package from `blocked_apps` and
      `app_limits`) from `RequestsCard` or the push notification button.
      **Install approvals, permission gating and the one-minute warning built (2026-10-24, needs
      the next APK and a device check):** one request store for "ask a parent first", identity's
      `GuardRequest` (`POST/GET /api/guard/requests`, `POST /api/guard/requests/{id}`; kinds `app`,
      `permission`, `site`; only the child's own parents answer, a request already waiting is
      returned without a second notice, an answered app or permission is not asked again). Both
      parents get a `family_safety` notice that opens the child's family member page
      (`/family/member/...`, docs/FAMILY_MEMBER_PAGE.md; the old `/guardian?child=...`
      opens that child's page),
      where `RequestsCard` ("... is asking") approves or denies inline; the child hears the answer.
      *Install approvals* (rule `install_approval`, on unless a parent switches it off under the
      child's apps): the guard records the phone's user-installed apps the first time it runs on a
      protected phone (the baseline); an app installed later stays closed ("... needs a parent's
      OK", or "A parent said no") until a parent approves it, and the parents are asked once per
      app (`InstallApprovals`, JVM-tested; the guard listens for installs and checks every minute;
      needs `QUERY_ALL_PACKAGES`, fine for a sideloaded app). *Per-permission gating* (rule
      `permission_gating`: location, camera, microphone, contacts, sms, phone, photos, calendar,
      nearby): when Android's "Allow ... to ...?" dialog asks for a gated kind that app has no
      approval for, the guard dismisses it (a denial) and asks the parents; once approved the
      child grants it normally (`PermissionGate`, JVM-tested). Without device-owner rights the
      guard cannot change a permission itself: a grant made from Settings -> App info ->
      Permissions is not caught, and the dialog is recognised by its English text. *One-minute
      warning*: the status now names the next lock (`next_lock_at`, `next_lock_reason`: bedtime,
      school, or the day's limit at today's pace); the guard checks the clock every ten seconds
      and, a minute before, shows a heads-up notice and a toast ("Bedtime in one minute..."), and
      the same for the app in front when it has one minute of its own left (`LockWarning`,
      JVM-tested). Bedtime and school now also lock on the phone's clock the moment they start,
      without waiting for the next status.
      *Ten- and five-minute warnings, and checking time used (2026-11-10)*: ten and five minutes
      before any lock (bedtime, school, chores first, the day's limit) the guard shows a dialog
      over the app in front (`TimePanelOverlay`, an Accessibility overlay) with the minutes
      left, today's used/allowed time and "Ask for more time" (the same request as the lock
      screen); the one-minute heads-up stays a notice. Each stage shows once per lock
      (`LockWarning.Tracker`), and starts over when the lock moves 15+ minutes away (time was
      given). Time used: a **Screen time** Quick Settings tile shows time left (or used, with
      no limit) and opens the same panel; Android 13+ offers to add it once on a limited
      child's phone. Only real use counts: time behind the lock screen
      (`KEYGUARD_SHOWN`..`KEYGUARD_HIDDEN`) is not screen time (`ForegroundTime`).
- [x] **Web filtering.** On-device VPN/DNS filter with category lists, allow/block lists,
      safe-search enforcement, an "ask a parent" request flow, and Qustodio-style bypass
      blocks (unsupported browsers, split-screen, safe mode).
      **DNS filter built (2026-10-24, APK after 437, needs a device check):** a parent switches
      the filter on under the child (`WebFilterControls`; rules `web_filter` with `enabled`,
      `adult`, `safe_search`, `block`, `allow`). On the phone `WebFilterService` is a VPN that
      routes only its own DNS address (10.111.222.2), so every other packet leaves as usual and a
      fault can only stop names resolving. `WebFilterRules` decides each name: the allow list
      wins (open resolver 1.1.1.1), then the block list ("no such site"), then safe search
      (Google, YouTube, Bing and DuckDuckGo answered with their safe-search addresses), then
      everything else through Cloudflare for Families (1.1.1.3: adult and malware). The guard
      starts it once Android's one-time VPN prompt was accepted (Phone protection card -> Web
      filter -> Allow), covers the VPN's Disconnect dialog, and reports `filter_disabled` if it
      is revoked. DNS and packet framing are pure, JVM-tested classes (`DnsMessage`, `IpUdp`).
      Known gaps: a browser set to its own secure DNS (DoH) or Android's strict Private DNS
      bypasses a DNS filter; **one-tap category blocks** (`social`, `gaming`, `streaming`, `chat`,
      `gambling`, `vpn` in `services/common/screen_time.py:WEB_FILTER_CATEGORIES`,
      `WebFilterRules.activeBlock` and `WebFilterControls.tsx`, shipped 2026-10-27) complement
      Cloudflare's adult/malware resolver, while `allow`/`allow_until` still wins over a blocked
      category.
      **Notification / social monitoring built (2026-10-27):** `MediaSessionListenerService`
      (`onNotificationPosted`) and `SocialNotificationMonitor` (pure, JVM-tested) extract incoming
      social/chat notifications on a protected child's phone when `monitoring != "off"`, deduplicate
      within 10 minutes, ignore system/media-transport/ongoing/SMS packages, and post them to
      `/api/activity` (`feature: "social"`, `event: "notification"`, `detail: {package, sender,
      body}`) so `concern_monitor`, the local-LLM `second_pass`, and `guardian_recap` (`comms`
      `social_messages` / `social_apps`) cover Snapchat, Instagram, Discord, WhatsApp, and other
      messaging apps alongside SMS.
      **"Ask a parent" built (2026-10-24, needs the next APK and a device check):** when the filter
      blocks a site - the parent's block list, or the family-safe resolver's 0.0.0.0 answer, now
      also counted as `blocked` in the web activity - the phone shows "... is blocked" with an "Ask
      a parent" button (once per site every half hour; an ordinary Jarvis notice whose button is
      the push callback `guard_ask`, the same path as the route). A child can also ask from Health -> Today (`AskForSiteCard`, shown when their
      phone filters websites; it lists only their own waiting requests). A parent allows the site
      for an hour (`web_filter.allow_until`, `{domain: ISO end}`, pruned when it runs out) or
      always (moved from the block list to the allow list), or says no. The status carries
      `web_allow` (the allow list in force now) and the phone checks the end time itself, so an
      hour ends on time offline (`WebFilterRules.activeAllow`, JVM-tested).
      **Bypass blocks built (2026-10-24, needs the next APK and a device check), without
      device-owner rights:** *Apps that get around a DNS filter* (`FilterBypass`, JVM-tested): every
      app that declares a VPN service (found on the phone, whatever its name), plus one reviewed
      list in `FilterBypass.KNOWN` with the reason for each (Tor Browser, Orbot, the Opera
      browsers with their built-in VPN or proxy, Puffin, Intra). While the parents have the
      filter on, the guard closes them like a blocked app ("... is off while the web filter is on";
      `GuardRules` `BLOCK_BYPASS`, after the screen-time lock and the parents' own blocks; a
      parent unlock lifts it) and the parents hear once per app (`bypass_app`, with its name).
      *Encrypted DNS*: the filter answers "no such site" for the DoH/DoT providers in
      `WebFilterRules.ENCRYPTED_DNS_HOSTS` (Google, Cloudflare, Quad9, OpenDNS, NextDNS, AdGuard,
      CleanBrowsing, Mullvad, Control D) and Firefox's canary name, so a browser set to its own
      secure DNS falls back to the phone's DNS; no "Ask a parent" notice for these, and a parent
      can still allow one. *Private DNS*: the phone reads Android's strict Private DNS hostname
      (`LinkProperties`), reports it (`private_dns`, with the host) and shows it in the father's
      Devices section; the guard covers Settings' Private DNS dialog while the filter is on
      (`private_dns_attempt`; recognised by its English text). *The VPN switched off or replaced*:
      `filter_disabled` as before, `other_vpn` when another VPN runs in its place, and every ten
      minutes the guard puts Android's "allow this VPN" prompt back in front of the child while
      consent is missing (`FilterBypass.shouldPrompt`). *Split screen and picture-in-picture*: the
      guard checks every app window on screen (`TYPE_WINDOWS_CHANGED`), not only the one in front;
      a blocked app beside another ends the split screen before going home, and one in
      picture-in-picture is dismissed (`GuardRules.clearFor`). *Safe mode*: Android runs no
      downloaded app there, so the guard cannot stop it; it compares Android's boot counter
      (`Settings.Global.BOOT_COUNT`) with the one it last ran under and reports each start
      without it at the next normal start (`boot_without_guard`, "safe mode, most likely";
      `GuardRules.bootsWithoutGuard`). Tamper reports now wait on the phone until the server takes
      them (offline, or straight after a start), carry an optional detail (gateway
      `_TAMPER_EVENTS`, identity's `guard_tamper` device event), and the Devices section words
      them (`lib/guardTamper.ts`). *What a family app cannot do without device owner, plainly:*
      prevent safe mode (`DISALLOW_SAFE_BOOT`), keep the VPN always on with "block connections
      without VPN" (only the child can say yes to the VPN prompt, and only from Settings), switch
      Private DNS back itself, or close a VPN that keeps running in the background after its app
      is closed (it is reported). Not caught at all: a browser given an encrypted-DNS provider by
      bare IP address (no lookup to refuse), Private DNS changed from somewhere other than that
      dialog (reported, not covered), and a mainstream browser's in-app proxy settings.
      Categories stay Cloudflare's (adult and malware; no per-category choice). *Device checks
      needed:* whether this Android build's picture-in-picture window accepts "dismiss" from an
      accessibility service (if not, the cover shows but the small window stays), that ending a
      split screen then going home clears both halves, that `BOOT_COUNT` advances in safe mode,
      and the Private DNS dialog's wording on Samsung.
- [x] **Location guardian.** The geo service already holds live location, history, zones and
      trips; add parent-facing place alerts (arrive/leave), ring device and battery, and the
      one-device-at-a-time live view.
      **Built:** parent-facing place alerts are geo's presence notices (an arrival/departure to the
      family who may see the person; an important place is a `family_safety` notice to the people
      chosen for it, `services/geo/main.py` `_notify_presence` + `family_safety.place_payload`); the
      battery is on each device card (`/api/user-panel/devices/{device_key}/battery`,
      `DevicesSection`); and the one-device-at-a-time live view is the member page's focused map
      (`MiniMapCard` -> `LiveFamilyMap focusUserId`). **Ringing a child's phone is built
      (2026-10-25):** `POST /api/guardian/find-phone/{user}` (`services/gateway/family_safety.py`)
      rings another member's phone with the same priority-5 `find_phone` notice the watch's button
      sends, only for someone identity's visibility rule allows (a minor's parent, or the person
      themselves), with a 30-second cooldown per person; `FindPhoneCard` on the member page's
      Location section (a parent's Find my phone). Tests: `services/gateway/tests/test_push_senders.py`,
      `services/ui/src/components/member/FindPhoneCard.test.tsx`.
      **Child Geofences & Place Arrival/Departure Alerts built (2026-10-27):** Configurable per-child
      place alerts for Home Assistant zones (`zone.[a-z0-9_]+`, such as School, Home, Church, Activities)
      stored in `ScreenRules.geofence_alerts` (`arrive: bool`, `depart: bool`). When a child arrives or
      departs from a configured place, `services/geo/main.py:_notify_presence` routes a direct `family_safety`
      alert to their parents with an estimated ETA home upon departure (`GeofenceAlertsCard.tsx` on
      Guardian and member Location pages). Tests: `services/geo/tests/test_presence_alerts.py`,
      `services/ui/src/test/GeofenceAlertsCard.test.tsx`.
- [ ] **Tamper resistance.** Device-admin uninstall protection, restart on boot
      (`BootReceiver` exists), split-screen/multi-user detection, tamper alerts to parents -
      with a parent access code as the offline unlock/verify escape hatch.
      **Layer 1 built (2026-10-24, needs a device check):** on a minor's phone
      (`status.protected`), `GuardAdminReceiver` (device admin: no plain uninstall) and
      `GuardService` (Accessibility) cover Jarvis's uninstall dialog, its App info /
      device-admin / Accessibility pages with `GuardScreenActivity`, where the child asks a parent
      to unlock (`POST /api/guard/unlock-requests` with the phone's registered key; both parents
      get Approve N min / Deny in their Jarvis app, only a parent's own session answers, the
      phone reads only its own request and unlocks until the hub's `until`; requests expire
      after ten minutes; no password is typed on the child's phone; the window also lifts any
      screen-time lock). Each covered uninstall attempt is reported as `uninstall_attempt`. The
      same service enforces
      screen time (4b): while `locked` it covers the whole screen - the home screen included -
      with a full-screen Accessibility overlay (`GuardOverlay`, a `TYPE_ACCESSIBILITY_OVERLAY`
      window owned by the service, so Home and Back cannot leave it and no extra permission is
      needed; built 2026-10-26, needs a new APK), leaving only the always-allowed apps (calls,
      texts, Jarvis) and the system screens open. The window is forced over every system bar
      (`FLAG_LAYOUT_NO_LIMITS` with only the keyboard inset still fitted), because a tablet's
      taskbar and wide navigation strip otherwise left part of the screen visible and usable and
      the lock was not really full screen; the keyboard inset stays fitted so a parent can type
      their login with the lock up. It shows the reason, an "Ask for more time" button and a
      "Message a parent" button (the family chat, since a child who cannot get in
      is exactly who needs to reach one). Both are painted **over** the lock as a sheet inside the
      same view (`POST /api/screen-time/requests` for the ask, `POST /api/guard/message` for the
      message, which opens the 1:1 Nextcloud Talk room with each parent and sends the text), so the
      lock stays up underneath and the child never lands on a page of its own - the old buttons
      took the lock down and deep-linked to `/health`, which had no route and rendered blank. The
      lock also offers "Open Jarvis" (Jarvis is always allowed; the lock comes back when the child
      leaves it). The whole screen scrolls, so the parent's login fields
      stay reachable with the keyboard up, and the way out of the lock is always a parent's own
      login or their offline code - a lock is never a dead end. Switching device admin or the guard off
      reports to `POST /api/guard/tamper` and both parents get a notice; `GuardWatch` reports a
      guard that was on and is now missing. Decisions live in pure `GuardRules` (JVM-tested).
      Setup is the `PhoneProtectionCard` on the child's Health page (device admin, then
      Accessibility; Android 13+ first needs App info ⋮ -> Allow restricted settings for a
      sideloaded app). Needs APK 437 or later on the phone. **Offline parent code (2026-10-24,
      APK after 437):** a parent sets 6-12 digits (`PUT /api/guard/offline-code`, shown under the
      child's controls); identity keeps only a PBKDF2-SHA256 verifier (`GuardOfflineCode`).
      **Delivery (2026-11-21):** the verifiers (salt, iterations, hash; never a code) ride on the
      device's regular status refresh, `GET /api/screen-time/{u}/status?device_key=...` (gateway),
      which passes the `device_key` to identity's `GET /api/screen-time/{u}/rules`; identity adds
      `offline_codes` only when the caller is the child themselves naming one of their own
      registered, non-revoked devices, or the device's own PC agent key. A parent reading the
      child's rules, another member, or a revoked or unknown device gets no field at all. The
      approval of an unlock request still carries them too. The phone (`GuardApi.refreshStatus`,
      `KEY_OFFLINE_CODES`) and the PC (`HubStatus.OfflineCodes`, `offline.codes.json`) replace
      their stored set on every answer that has the list, so a set, changed or deleted code
      takes effect the next time the device is online (an empty list clears it); an answer
      without the field (an older hub) keeps the last good set. Before this, a device learned
      the codes only from an approved unlock request, so a child who had never asked had a
      tablet on which no offline code could ever work. The member page's Devices section lists
      each parent's code as set or not set and says plainly when no parent has set one. With no connection the guard screen takes the code, checks it on the
      phone (`OfflineCode`, five wrong tries then ten minutes), lifts the guard for ten minutes
      and reports `offline_unlock` to both parents once the phone is online again. Safe mode and
      factory reset still get around Layer 1; a start in safe mode (or any start in which the
      guard never ran) is now reported at the next normal start (`boot_without_guard`), and a
      blocked app kept visible in split screen or picture-in-picture is closed (see Web
      filtering). Known gap to check on a device: pages
      are recognised by the text "Jarvis OS", and the guard's own Accessibility page is labelled
      "Jarvis screen guard", so it may not be covered on every phone (`GuardRules.APP_LABEL`).
      **Layer 2 (built 2026-10-25, needs a new APK, optional per phone): device owner.** Set once
      over USB on a phone with no accounts signed in: `adb shell dpm set-device-owner
      com.jarvisos.app/.GuardAdminReceiver` (sign out Google accounts first, sign back in after).
      While the phone is the device owner and `status.protected`, the guard re-applies through
      `DevicePolicyManager` at device-admin enable and on every status refresh (`DeviceOwnerGuard`;
      the decisions are in pure, JVM-tested `DeviceOwnerRules`): `setUninstallBlocked` on Jarvis's
      own package, so Android refuses the uninstall outright (beyond Layer 1's dialog cover), and
      `addUserRestriction` for `DISALLOW_SAFE_BOOT` (safe mode no longer starts without the guard),
      `DISALLOW_FACTORY_RESET` (the reset is refused, so a phone cannot be wiped to escape),
      `DISALLOW_USER_SWITCH`, `DISALLOW_ADD_USER`, `DISALLOW_DEBUGGING_FEATURES`, `DISALLOW_CONFIG_VPN`,
      `DISALLOW_CONFIG_PRIVATE_DNS`, `DISALLOW_INSTALL_UNKNOWN_SOURCES`,
      `DISALLOW_INSTALL_UNKNOWN_SOURCES_GLOBALLY`, `DISALLOW_CONFIG_DATE_TIME`,
      `DISALLOW_APPS_CONTROL`, and `DISALLOW_MOUNT_PHYSICAL_MEDIA`. In addition (built 2026-10-27),
      `DeviceOwnerGuard.enforce` configures Android's always-on VPN (`setAlwaysOnVpnPackage`), optionally
      passing `lockdownEnabled: true` (`vpn_lockdown` / `web_filter.lockdown`) to block all network traffic
      without active VPN, configures the OS system update policy (`setSystemUpdatePolicy`: `automatic`,
      `windowed` maintenance window, `postpone`, `default`), provisions trusted household Wi-Fi networks
      (`wifi_networks` via `WifiManager`), installs and removes trusted household X.509 root certificates
      (`ca_certs` via `dpm.installCaCert` and `dpm.uninstallCaCert`), suspends blocked and unapproved apps
      at the OS launcher level (`setPackagesSuspended`), silently uninstalls packages queued in
      `rules.uninstall_apps` via `PackageInstaller.uninstall`, silently installs verified APKs on device-owner
      phones via `PackageInstaller.Session`, and applies a dedicated COSU kiosk allowlist
      (`rules.kiosk_mode` + `rules.kiosk_apps`) via `setLockTaskPackages` (and Layer 1 `GuardRules`
      on non-device-owner phones). Managed via `DevicePolicyCard.tsx` on the Guardian page (`/guardian`). A
      screen-time lock (a parent's Pause / Lock now, bedtime, school, the day's limit) is then a
      **real OS lock**: `lockNow()` puts Android's own lock screen up once when a lock starts,
      while the cover activity pinned with lock-task (kiosk) mode still shows why and offers the
      ask-a-parent unlock or the offline code. The always-allowed apps (calls, texts, Jarvis) still open
      after the child unlocks, so a call is not blocked and the ask-a-parent screen stays
      reachable. On a phone that is not a device owner every device-owner call is skipped and the
      full-screen Accessibility overlay (Layer 1) is the whole of the lock, so the lock still
      covers the home screen and cannot be left with Home or Back. When the server says a phone is no longer a minor's
      (`status.protected` false, from an answer rather than a default) the guard takes the
      restrictions and the uninstall block off again; while the phone has no status yet they stay,
      so an offline spell never weakens protection. Remaining limits: the lock is still a lock
      screen the child unlocks with their PIN (and in that moment gets calls, texts and Jarvis);
      device owner blocks the safe-boot *setting*, not a recovery key combo on every OEM; `lockNow`
      needs a lock screen set, else it only turns the screen off; the Accessibility overlay cannot
      cover the notification shade or the power menu; and the restrictions cannot be lifted while
      the phone cannot reach the server. To retire a device-owner phone, change the child's family role so the server reports
      it not protected and the guard clears the restrictions, then reset.
      **No way around the lock with a watch, a car or a messenger (built 2026-11-17).** While a
      lock is in force (protected, locked for any reason including bedtime, no parent unlock
      window; `LockCommsRules`): (1) on a device owner, every watch companion app (Galaxy Wearable
      and its per-model plugins, the Wear OS and Pixel Watch apps, Fitbit, Garmin Connect and
      Garmin Messenger; future `com.samsung.wearable.watch*` plugins by prefix) and every
      messaging app (the default SMS app, the known SMS/RCS apps and messengers, even ones on the
      always-allowed list, plus the parents' `rules.lock_suspend_apps`) is suspended. A suspended
      app cannot open and Android hides its notifications from the shade and from notification
      listeners, which is how a watch mirrors them, so nothing reaches the wrist to read or answer.
      Incoming texts still arrive: measured on Android 17, a text sent while the default SMS app
      was suspended was stored in the SMS provider with its notification hidden, and the
      notification came back on unsuspend. The suspension shares one set with the blocked-app
      suspension, so lifting the lock unsuspends exactly what it added. The dialers, Telecom,
      in-call and emergency packages and Jarvis are never suspended, and Bluetooth is never
      switched off. (2) Outgoing calls go only to the parents (`lock_call_allow`, from each
      parent's own `phone_number`, E.164; `HOUSEHOLD_PHONE_COUNTRY_CODE` completes a number saved
      without one) or to an emergency number: `LockCallFilterService` holds Android's call
      redirection role and cancels anything else. Telecom hands it every outgoing call, from the
      phone or from a watch or car over Bluetooth, and never an emergency call, so 911 always works.
      The role is a one-time consent in the guard setup card and shows as "Lock call filter" in
      the parents' device status. Until it is granted, a locked device owner sets
      `DISALLOW_OUTGOING_CALLS` (emergency calls still go out) and lifts only its own on unlock.
      The lock-task allowlist includes the default dialer and the in-call screens, so the lock's
      "Call a parent" (`parent_contacts`) opens the dialer. Texting a parent goes through Jarvis's
      family chat: Android gives no app but the default SMS app a way to let some outgoing texts
      through and stop others. Out of scope: LTE watches (they have their own number and
      connection); incoming calls are not filtered, so a call can always be answered.

### Watching (Bark parity)

- [x] **Content monitoring, local models only.** Analyze the collected streams (messages,
      calls, web, music, app usage) for what a parent needs to know - self-harm, bullying,
      isolation, secret-keeping patterns - classified by concern level with per-child
      sensitivity (all / severe / none); serious categories always on.
      **Built (2026-10-24), local and deterministic:** every activity event recorded for a minor
      is scanned as it lands (`services/common/concern_monitor.py`, run from telemetry's
      activity route): text messages sent and received, media titles, sites and page names,
      against a small reviewed phrase list (whole words, case-insensitive) in levels - severe
      (self-harm, affectionate exploitation and grooming, threats), high (bullying, affectionate content,
      drugs, secrecy) and medium (alcohol and vaping, gambling). Hits are kept for the recap
      (`tel:concerns:{child}`) with a short excerpt; the child's sensitivity
      (`monitoring` in their rules: `all`, `severe` (default), `off`) decides what pages both
      parents at once (`family_safety`, deduplicated per child, category and day; self-harm and
      exploitation always page, at priority 5). Adults are never scanned.
      **Local-model second pass built (2026-10-24):** each phrase-list hit is read in context by
      the household's own model before anyone is paged (`services/common/concern_review.py`,
      called from telemetry's `guardian.second_pass`): the model at `llm_local_url` named by the
      new setting `guardian_monitor_model` answers whether it is really a concern and how serious
      (JSON: concern, level, reason). A "no" keeps the hit on record marked `dismissed`, pages
      nobody and leaves it out of the recap; a "yes" may change its level, and its reason rides
      along in the parents' notice and on the recap ("Checked by the local model: ..."). Self-harm
      and exploitation are never silenced by a model: a doubt is recorded beside the hit and both
      parents are still paged. With no model configured, or when it is unreachable or answers
      nonsense, the phrase list decides exactly as before; the reason is logged and kept on the
      hit (`review: {by: "phrases", reason}`), nothing is dropped. Set `guardian_monitor_model`
      in Settings -> AI & Compute to turn it on.
- [x] **Photo & video safety scanning (Bark parity; local vision AI; built 2026-10-27,
      collectors wired 2026-11-09).**
      Three collectors feed the scanner, all only on a protected child's phone with `photo_scan`
      kept on by a parent, and only after Android's media permission is granted once in
      Settings -> Phone reports -> Photos & videos:
      a 30-minute `PhotoScanWorker` samples new gallery/download images and videos
      (`MediaStore.Files`, a 7-day look-back on the first pass, a per-item cursor and seen list
      in `jarvis_photo_scan`); `CommsCollector` samples picture/video **MMS parts** (sent and
      received) as each new message is read; and `MediaSessionListenerService` samples an
      **incoming chat image** that a messaging app puts in its notification (`EXTRA_MESSAGES`
      `uri`/`type`). Each item becomes a downscaled JPEG (about 1024 px, quality 70) and goes to
      `POST /api/guardian/media/scan` -> `/api/telemetry/media/scan`. Evaluated using household
      vision AI (`vision_ocr_proxy_url` / `llm_local_url` via
      `services/common/concern_review.py:media_messages` and `parse_media_verdict`) across affectionate
      content/appearance, violence/weapons, drugs/alcohol, self-harm, and cyberbullying. Strict privacy
      boundary: raw image/video binary bytes are **never** written to disk, and Jarvis never renders
      a concern image. The downscaled JPEG's encoded payload is held in Redis encrypted with Fernet
      for 30 days, solely so an authorized parent or administrator can download it as a file for
      review; the AI verdict (`category`, `level`, `excerpt` description, and `review`) is recorded in
      `tel:concerns:{child}`. Severe concerns immediately page both parents via `family_safety`
      notices and are summarized in Sunday recaps. **What is not visible:** an end-to-end chat
      app's private conversation (Snapchat, WhatsApp, Instagram, Telegram) is its own - Android
      gives no other app the outgoing side, so only media the app saves to the gallery, picture
      messages, and images the app itself shows in a notification are scanned. Tests:
      `services/telemetry/tests/test_guardian.py`, `services/gateway/tests/test_family_member_page.py`,
      `PhotoScanMonitorTest.java`.
- [x] **Video call checks and the Video calls block (built 2026-11-17).**
      The apps and sites live in `services/common/data/video_calls.json` (configuration, read once
      at start; a parent can replace either list per child in Guardian, Video calls), resolved by
      `services/common/video_calls.py` into the guard status as `video_calls`. On a protected
      child's phone `GuardService` (via the pure `VideoCallRules`) treats a listed app in front, or
      a listed browser whose address bar shows a listed site (FaceTime web links in Chrome first),
      as a call only while Android's audio mode is in communication or a camera is open. Then,
      after 10 s, it takes `AccessibilityService.takeScreenshot` every `interval_s` (default 45)
      up to `max_frames` (default 20) per call, downscales it in memory with the photo encoder and
      sends it to the same `/api/guardian/media/scan` with `media_type: "video_call"` and the call
      in `metadata` (app, package, site, call id, start, frame index). Nothing is written to disk.
      **A false positive must never trigger anything:** the server keeps every flagged frame like
      a flagged photo (same encrypted image, same review and export), but a parent is notified
      only when a second, stricter vision check (`concern_review.media_verify_messages`, told
      what to look for and not what the first look said) agrees, on at least `corroborate_frames`
      (default 2, never fewer) frames of the same category in the same call, and then once per
      call and category. Anything less is labelled "Unsure, not sent". A flag never blocks or
      changes a setting. The Video calls switch (`video_calls.block`, a parent's action, also one
      tap on a video-call concern) adds the apps to `blocked_apps` and the sites to the web
      filter, and the guard closes a listed site in the browser with its own cover screen.
      Limits: an app that marks its window secure gives a black frame, which is reported
      (`videoCallLast: blank_screen`) and not sent; a browser not in the list, or one whose
      address bar view id changed, is not recognised; the phone reports whether it can take
      screenshots (`videoCallCapture`) on the Devices section. Video-call concerns are private
      communication (`COMMS_FEATURES`). Tests: `services/telemetry/tests/test_video_call_scan.py`,
      `services/tests/test_video_calls.py`, `VideoCallRulesTest.java`, `VideoCallChecks.test.tsx`.
- [ ] **Alerts and reports.** Only the highest concern pages a parent immediately; a Sunday
      weekly recap (telemetry's report pipeline) with top apps, contacts, sites and standout
      moments; Jarvis chat answers "how was Emma's week?" the way Bark Assistant does.
      **Weekly recap built (2026-10-24):** `services/common/guardian_recap.py` builds a child's
      Monday-Sunday from what was reported - screen time (daily average, change from last week,
      late nights after 22:00 household time), top apps, what they played and watched, sites
      visited and blocked, how many calls and messages with how many people (never content),
      Bible days and the week's concerns, plus a few highlights. Telemetry sends it to both
      parents on Sunday from 18:00 household time (once per child and week, kept 12 weeks);
      `GET /api/guardian/recap/{child}` builds it on demand for the parents' page. Jarvis chat
      answers a parent's "how was Emma's week?" / "how is Sam doing?" from the same recap in
      plain words (`guardian_recap.asked_about` / `spoken`, only for the caller's own children,
      before any model is asked).

### Discipleship (what those apps do not have)

- [x] **Recommendations and positive, Biblical direction (all six lanes built).** Jarvis reads the digital profile
      and suggests rather than scolds: an artist whose lyrics are not appropriate maps to a
      Christian artist with a similar style (genre, era, energy); a **YouTube video or
      creator** with a negative theme is first *redeemed* - the same theme told well, by a
      creator who lifts people up - and only redirected when redeeming is not possible; a
      show becomes a better-fit alternative, a game a family pick, and the devotional library
      answers what the week actually showed. Matching works on themes and styles, not names:
      music first (a small reviewed genre map), then video (topic and creator themes), then
      podcasts, books, games and activities. Every suggestion says why it was made, the
      member it is for sees it (suggestions are theirs; the raw feed behind them is not),
      and a parent can bless or block a lane: identity's `RecommendationLanes` keeps the
      blocked lanes (`GET/PUT /api/recommendation-lanes/{user}`, a minor's parents change them,
      the member reads theirs), each `/api/recommendations/*` route answers
      `{"recommendation": null, "blocked": true}` without reading data for a blocked lane, and
      the parent's switches sit under the child on Health -> Today (`SuggestionLanesControls`,
      next to the screen-time controls).
      First brick (music): a reviewed genre/artist map (`services/common/music_recommendations.py`)
      plus `GET /api/recommendations/music` returning a suggestion derived from the member's
      listening, and a suggestion in the dashboard's For You widget. Raw feed stays parents-only.
      Second brick (video): a reviewed theme/creator map (`services/common/video_recommendations.py`)
      plus `GET /api/recommendations/video` returning a suggestion derived from the member's
      watching - themes first redeemed (wholesome creator, same kind of content), then
      redirected to a wholesome activity when no redeemed equivalent exists - and a
      suggestion in the dashboard's For You widget. Raw feed stays parents-only.
      Third brick (podcasts): a reviewed theme/show map (`services/common/podcast_recommendations.py`)
      plus `GET /api/recommendations/podcast` returning a suggestion derived from the member's
      listening - themes first redeemed (wholesome Christian shows, similar topic/style), then
      redirected to an audio drama or family walk when no redeemed equivalent exists - and a
      suggestion in the dashboard's For You widget. Raw feed stays parents-only.
      Fourth brick (books): a reviewed theme/author map (`services/common/book_recommendations.py`)
      plus `GET /api/recommendations/book` returning a suggestion derived from the member's
      reading - themes first redeemed (wholesome/classic literature, similar genre), then
      redirected to uplifting family reading when no redeemed equivalent exists - and a
      suggestion in the dashboard's For You widget. Raw feed stays parents-only.
      Fifth brick (games): `services/common/game_recommendations.py` places the week's games
      (per-app foreground time plus media-session titles) into reviewed themes - shooter, horror,
      mature open world, open sandbox, fighting, gambling-style - weighted by time played; the
      most-played one gets a like-for-like swap (Fortnite -> Rocket League, GTA -> LEGO City
      Undercover, Roblox -> a family Minecraft world) or, for spins and loot boxes, a family board
      game night. Games already in good shape get nothing. `GET /api/recommendations/game`.
      Sixth brick (activities): `services/common/activity_recommendations.py` reads the week's
      phone pattern in the household timezone - late nights (last use at or after 22:00 on two or
      more days) suggest a phone-free wind-down, long days (four hours or more on three days)
      suggest time outside - and never repeats the numbers. `GET /api/recommendations/activity`.
      All six kinds render in one `recommendations` dashboard widget ("For You",
      `RecommendationsWidget`), on by default for every role; it shows only what the server
      derived, an explicit empty state when there is nothing yet, and per-kind failures.
- [x] **Who sees what (the visibility rule) (enforced in code: identity `may_view_raw_data`, `GET /api/internal/may-view-raw`).** The collected data is parents-only: a minor's
      profile - every raw section - is open to both parents (including the linked mother
      under `docs/ROLES.md`) and to no one else; a minor does not browse their own raw feed,
      and siblings never see each other. The member's own view is the *output*, not the
      collection: their suggestions, recommendations and their own lanes are theirs to see
      and act on, never the stream behind them. The father and the mother see each other's
      collected data (mutual, read-only: neither manages the other's rules); an adult
      child's data is their own to share or hold.
- [x] **Prayer and guidance.** The parent view pairs the week's real activity with Scripture:
      prayer prompts grounded in what actually happened, conversation starters from the
      devotional library, and a talk journal. Jarvis drafts gentle notes a parent reviews
      before sending - never sent automatically.
      **Built (2026-10-24):** the parents' page, since replaced by the **family member page**
      `/family/member/{child}` (docs/FAMILY_MEMBER_PAGE.md; Health -> Family guardian opens
      the guardian page `/guardian`, and concern and recap notices open the child's page;
      `/guardian?child=...` opens it too). Its Faith & growth section
      shows one child at a time: the week (`RecapCard`),
      **Praying for ...** (`services/common/guidance.py`: for each signal in the week - a concern,
      late nights, more phone time, blocked sites, Bible reading - a prayer, a KJV verse and a
      conversation starter, most important first; a quiet week gets a blessing), a **talk
      journal** (identity `GuardianNote`, the writer's own unless shared with the other parent;
      the child never sees it); the timeline and every control have their own sections. "Write ... a note" turns a
      starter into an editable note the parent sends through the family chat themselves.
      The starters are reviewed text, not yet drawn from the devotional library.
- [x] **A voice for the quiet ones.** One-tap "I need to talk", burden signals (reusing
      check-ins) and private note lanes (mom<->dad, parent<->child) so nobody has to say it out
      loud first.
      **"I need to talk" built (2026-10-24):** a child's card on Health -> Today picks one or both
      parents and an optional short note (`POST /api/guardian/talk`; only the caller's own
      parents can be reached); the parent gets a `family_safety` notice that opens the child's
      family member page. Private lanes are the family chat's direct conversations. **Burden signals:** when a
      child's own morning check-ins show low mood or energy (1-2 of 5) on three of the last
      five, both parents get one gentle notice that week ("... has had a few hard days"), never
      the answers (`services/common/burden.py`, checked when a check-in is saved).
- [x] **Sharing follows the family roles (`docs/ROLES.md`) (enforced; tests `services/health/tests/test_kid_mode_forced.py`, `services/gateway/tests/test_fasting_share_roles.py`).** Minor rules stay circle-on and
      locked; children never see parents' private sections; kid mode respected throughout.

**Build order (profile first):** (1) the digital profile store and the activity recorders
around it - DONE (trivia wins, media plays, app pages, Bible chapters, imported devotional/
study-book reads, external media sessions, general phone usage, per-app foreground time,
calls and SMS all land on the profile); (2) the Android collection engine - usage,
media sessions, calls and SMS DONE (video covered by media sessions + per-app foreground
time); (3) Jarvis recommendations from the profile - DONE (music style matching,
video themes redeemed or redirected, podcasts, books, games and activities, and a parent's
bless/block per lane); (4) time budgets and routines;
(5) app control and the web filter - app blocking, per-app limits, install approvals,
per-permission gating, the one-minute warning, the DNS web filter, "ask a parent" for a
blocked site and the bypass blocks (apps around the filter, encrypted DNS, Private DNS, the VPN
switched off, split screen, picture-in-picture, safe-mode starts reported) DONE (needs the next
APK and a device check);
(6) monitoring alerts and the weekly recap - DONE (local phrase monitoring with a local-model
second pass, Sunday recap);
(7) the parents' page and the discipleship surfaces - DONE (parents' page, prayer and
guidance, talk journal, "I need to talk", burden signals, the Jarvis chat recap); the parents'
page became the family member page (docs/FAMILY_MEMBER_PAGE.md): Aura's layout, every section,
the father's technical Devices section, and the mother's view without technical data enforced
by the server.

## Acceptance

- [x] Each family member has a profile and their own Health day.
- [x] A planned dinner logs with one tap and shows calories, macros and portions (Recipes -> Week plan -> Log tonight's dinner).
- [x] Barcode lookup works with a permanent per-product cache; photo (nutrition label) and voice logging produce editable drafts.
- [x] Sleep and readiness show from manual data now and are device-ready; check-ins cover the no-wearable case.
- [x] Cycle tracking is recorded for every profile regardless of opt-in, private, shown only when the profile is female and the owner switches the panel on, and minors can share it only with their linked mother account. An adult can share with a spouse, who also sees phase-aware support suggestions clearly labelled as general ideas.
- [x] A family challenge is visible, joinable and shared in chat (Health -> Today -> Family challenge).
- [ ] A parent can open each child's profile and the shared parents' page; guidance and prayer
      prompts cite real activity, and every alert names its concern level.
- [x] Kid accounts never see calorie deficits or weight-loss framing.
