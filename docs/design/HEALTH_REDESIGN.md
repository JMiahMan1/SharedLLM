# Health Redesign - Research and Design Doc (Phase 1)

Branch: feat/health-redesign
Base: microservices
Phase: 1 (design doc only, no app code changes)

Status: DESIGN DOC ONLY. This phase produces a design document. No app code is changed in this phase.

> **Historical design record (re-verified 2026-12-18).** Phases 2-7 of this plan
> were implemented; the shipped Health Hub is documented in
> [../HEALTH_HUB.md](../HEALTH_HUB.md). The Phase 8-9 widget names used below
> (HealthRingsWidget, HealthSleepWidget, HealthNutritionWidget, HealthCycleWidget,
> HealthFamilyWidget) were never built under those names: what shipped is
> `HealthTodayWidget.tsx` + `HealthActivityWidget.tsx` (web) and
> `HealthWidget.java` + `HealthTodayWidget.java` (Android), documented in
> HEALTH_HUB.md and HEALTH_STEPS.md. Section 4 remains the feature-loss gate for
> `services/ui/src/test/HealthDashboardPage.test.tsx` — do not rewrite it.

## 1. Research Summary

We collected 49 screenshots across 8 health and fitness apps, saved under /Users/jeremiahsummers/Code/design-refs/health/ (outside the repo, never committed). Sources are listed in /Users/jeremiahsummers/Code/design-refs/health/SOURCES.md with each file's URL and collection date (2026-12-02).

Apps researched:
- Google Fit (Android) - 5 screenshots
- Apple Health (iOS) - 5 screenshots
- Apple Fitness (iOS) - 5 screenshots
- Fitbit (Android) - 5 screenshots
- Garmin Connect (iOS) - 13 screenshots (5 via Gummble + 8 via Screenies)
- Strava (iOS) - 9 screenshots
- Oura (iOS) - 1 screenshot
- Samsung Health (Android) - 6 screenshots

### Patterns observed across apps

Layout:
- Bottom tab bar with 3-5 tabs (Home/Summary, Challenges, Calendar, News Feed, More)
- Top-level dashboard screen with pinned metric cards
- Detail page per metric, reachable by tapping a card
- Large metric value at top of card, smaller label/unit below, small sparkline or chart to the right
- Section headers (INSIGHTS, DATA, Workouts, Trends, At a Glance)

Card shapes:
- Rounded-corner cards with subtle elevation/shadow
- Pill-shaped toggle chips
- Large metric numbers

Typography scale:
- Large display numbers for metric values
- Medium headings
- Small gray secondary text

Colour use:
- Brand accent color for active rings/progress (Apple red/green/blue move/exercise/stand rings; Google teal; Strava orange; Oura pink/purple; Garmin dark theme)
- Muted grays for inactive states

Charts/rings/gauges:
- Activity rings (close/open circles)
- Bar charts (steps by day, sleep stages)
- Sparklines
- Gauges (Body Battery)
- Line charts

Navigation:
- Bottom tab bar
- Back chevron
- Edit button on dashboard for customisation

Empty states:
- "No Data" text with subtle illustration/icon

Edit/customise flows:
- "Edit" button on dashboard to reorder/hide pinned cards

Motion:
- Card transitions
- Ring animations

Dark mode:
- Widespread dark themes (Apple Fitness, Strava, Oura, Garmin); light themes also used (Google Fit, Apple Health)

Phone vs tablet:
- Phone layouts use full-width cards
- Tablet layouts use multi-column grids

Widgets:
- Home screen widgets with compact rings/summary tiles

### What to borrow from each app (patterns only)

Jarvis keeps its own look, name, icons and colours. No logos, brand names, trademarked icon shapes or copied assets in the app.

Google Fit:
- Weekly target card with progress bar (Heart Points goal)
- Daily goals ring strip (7 small rings S-M-T-W-T-F)
- Insights section header above data cards
- Borrow: weekly target progress bar, 7-day ring strip, section headers

Apple Health:
- Pinned cards at top of Summary with Edit button
- "Show All Health Data" entry point
- Browse categories with big list tiles
- Borrow: pinned cards + Edit, browse-all entry point

Apple Fitness:
- Activity rings (Move/Exercise/Stand) with big numbers underneath
- Dark theme with bright accent rings
- Workouts list with sport icon, duration, date
- Borrow: ring + metric stack layout, workout list rows

Fitbit:
- Sleep score with bar chart and quality label
- Intensity minutes ring
- At a Glance grid of small cards
- Borrow: score + chart combo card, At a Glance grid

Garmin Connect:
- Dark dashboard combining activity and sleep
- Body Battery gauge (charged vs drained)
- Stress score with plain-language interpretation
- Cycle tracking view
- Borrow: gauge widgets, plain-language score interpretation

Strava:
- Social feed with kudos and comments
- Athlete Intelligence / personalized data insights
- Route discovery cards
- Borrow: social cheers/leaderboard style, insight cards

Oura:
- Readiness / Sleep / Activity three-score header
- Donut trend chart across dates
- Circle member sharing
- Borrow: three-score header row, trend sparkline

Samsung Health:
- Home screen checkable/editable items (steps, activity time)
- Energy score with color band
- Recovery messaging
- Borrow: editable home items, energy score band

## 2. New Information Architecture

Home dashboard: a customisable grid of metric cards. Each card shows a ring or goal progress bar, a big number, a label, and a small sparkline. Cards can be reordered, hidden, or resized in edit mode.

Metric cards (in order):
1. Rings / goal progress (ActivityRings - move, exercise, stand)
2. Steps (step count, 7-day avg, best day, miles estimate)
3. Heart points / active minutes (weekly target progress bar)
4. Sleep (sleep score, duration, quality)
5. Nutrition (calories, macros, water)
6. Fasting (current fast, timer, intention)
7. Cycle (period log, phase, next period)
8. Screen time (time left, locked/unlocked)
9. Family challenge (leaderboard, points, badges)

Tap-through detail pages:
- Each metric card taps to a detail page
- Detail pages show day / week / month charts
- Date range selector (D / W / M / 3M / Y)
- Event timeline grouped by day

Edit mode:
- Entered via Edit button on dashboard
- Reorder cards by drag
- Hide/show cards via toggle
- Resize cards (small / medium / large)
- Done button to save

Matching Jarvis dashboard widgets:
- HealthActivityWidget (steps ring + 7-day avg / best day / miles tiles)
- HealthTodayWidget (readiness / sleep / water / food / active-minutes / dinner rows)
- New: HealthRingsWidget (compact 72px activity ring)
- New: HealthSleepWidget (sleep score + duration)
- New: HealthNutritionWidget (calories + water)
- New: HealthCycleWidget (cycle phase + next period)
- New: HealthFamilyWidget (family challenge leaderboard)

Android home-screen widgets:
- HealthWidget.java (steps widget + sparkline 7 days, sizes 100x100 / 100x150 / 240x100 / 240x150)
- HealthTodayWidget.java (readiness / sleep / water / steps tiles)
- New: HealthRingsWidget.java (compact ring)
- New: HealthSleepWidget.java (sleep score)

## 3. Layouts and Wireframes

All layouts are mobile-first: phone (360 to 430 px), tablet, desktop. Light and dark modes supported.

### 3.1 Phone dashboard (360-430 px) - light mode

```
+-------------------------------------------+
|  Health              [Profile] [Search]   |
+-------------------------------------------+
|  Pinned                    [Edit]         |
+-------------------------------------------+
|  +-------+  +-------+  +-------+          |
|  | Rings |  | Steps |  | Active|          |
|  |  O 85%|  | 8,234 |  | Minutes|         |
|  +-------+  +-------+  |   150 |          |
|  +-------+  +-------+  +-------+          |
|  | Sleep |  | Food  |  | Water |          |
|  |  84   |  | 1,850 |  | 1.8L  |          |
|  +-------+  +-------+  +-------+          |
|  +-------+                                |
|  | Fasting |  +-------+  +-------+        |
|  | 14:22   |  | Cycle |  | Screen|        |
|  +-------+  | Day 12  |  | Time  |        |
|             +-------+  | 45m   |        |
|             +-------+  +-------+        |
|  | Family Challenge                  |    |
|  | You: 12,400 pts  [Leaderboard] >|    |
|  +-----------------------------------+    |
+-------------------------------------------+
|  [Summary] [Challenges] [Calendar] [More] |
+-------------------------------------------+
```

### 3.2 Phone dashboard - dark mode

```
+-------------------------------------------+
|  Health              [Profile] [Search]   |
+-------------------------------------------+
|  Pinned                    [Edit]         |
+-------------------------------------------+
|  +-------+  +-------+  +-------+          |
|  | Rings |  | Steps |  | Active|          |
|  |  O 85%|  | 8,234 |  | Minutes|         |
|  +-------+  +-------+  |   150 |          |
|  +-------+  +-------+  +-------+          |
|  | Sleep |  | Food  |  | Water |          |
|  |  84   |  | 1,850 |  | 1.8L  |          |
|  +-------+  +-------+  +-------+          |
|  +-------+                                |
|  | Fasting |  +-------+  +-------+        |
|  | 14:22   |  | Cycle |  | Screen|        |
|  +-------+  | Day 12  |  | Time  |        |
|             +-------+  | 45m   |        |
|             +-------+  +-------+        |
|  | Family Challenge                  |    |
|  | You: 12,400 pts  [Leaderboard] >|    |
|  +-----------------------------------+    |
+-------------------------------------------+
|  [Summary] [Challenges] [Calendar] [More] |
+-------------------------------------------+
```

### 3.3 Phone detail page (steps) - light mode

```
+-------------------------------------------+
|  Steps                [Back]              |
+-------------------------------------------+
|  8,234 steps           [Share]            |
|  Today                 [Date Range]       |
+-------------------------------------------+
|  [D] [W] [M] [3M] [Y]                     |
+-------------------------------------------+
|  | | | | | | |                             |
|  | | | | | | |                             |
|  | | | | | | |                             |
|  | | | | | | |                             |
|  S  S  M  T  W  T  F                      |
+-------------------------------------------+
|  Weekly avg: 7,890  Best: 12,400 (Tue)    |
|  Miles est: 4.1                             |
+-------------------------------------------+
|  Events                                   |
|  ---------------------------------------- |
|  Mon                                      |
|  [icon] Walk 3,200 steps  22 min          |
|  [icon] Run 5,100 steps  38 min           |
|  Tue                                      |
|  [icon] Run 12,400 steps  85 min          |
+-------------------------------------------+
|  [Summary] [Challenges] [Calendar] [More] |
+-------------------------------------------+
```

### 3.4 Phone detail page - dark mode

```
+-------------------------------------------+
|  Steps                [Back]              |
+-------------------------------------------+
|  8,234 steps           [Share]            |
|  Today                 [Date Range]       |
+-------------------------------------------+
|  [D] [W] [M] [3M] [Y]                     |
+-------------------------------------------+
|  | | | | | | |                             |
|  | | | | | | |                             |
|  | | | | | | |                             |
|  | | | | | | |                             |
|  S  S  M  T  W  T  F                      |
+-------------------------------------------+
|  Weekly avg: 7,890  Best: 12,400 (Tue)    |
|  Miles est: 4.1                             |
+-------------------------------------------+
|  Events                                   |
|  ---------------------------------------- |
|  Mon                                      |
|  [icon] Walk 3,200 steps  22 min          |
|  [icon] Run 5,100 steps  38 min           |
|  Tue                                      |
|  [icon] Run 12,400 steps  85 min          |
+-------------------------------------------+
|  [Summary] [Challenges] [Calendar] [More] |
+-------------------------------------------+
```

### 3.5 Edit mode (phone)

```
+-------------------------------------------+
|  Edit Dashboard            [Done]         |
+-------------------------------------------+
|  [ ] Rings (pinned)       [drag] [x]      |
|  [ ] Steps (pinned)       [drag] [x]      |
|  [ ] Active Minutes       [drag] [x]      |
|  [ ] Sleep                [drag] [x]      |
|  [ ] Food                 [drag] [x]      |
|  [ ] Water                [drag] [x]      |
|  [ ] Fasting              [drag] [x]      |
|  [ ] Cycle                [drag] [ ]      |
|  [ ] Screen Time          [drag] [ ]      |
|  [ ] Family Challenge     [drag] [ ]      |
|                                           |
|  Hidden cards:                            |
|  [ ] Cheers                               |
|  [ ] Coach                                |
|  [ ] Micro Lesson                         |
|  [ ] Weekly Digest                        |
|                                           |
|  Card size: [Small] [Medium] [Large]      |
+-------------------------------------------+
```

### 3.6 Tablet dashboard (768+ px) - light mode

```
+---------------------------------------------------------------+
|  Health                                    [Profile] [Search] |
+---------------------------------------------------------------+
|  Pinned                                                [Edit] |
+---------------------------------------------------------------+
|  +-----------+  +-----------+  +-----------+  +-----------+  |
|  |   Rings   |  |   Steps   |  |  Active   |  |   Sleep   |  |
|  |    O 85%  |  |   8,234   |  |  Minutes  |  |    84     |  |
|  +-----------+  +-----------+  |   150/wk  |  +-----------+  |
|  +-----------+  +-----------+  +-----------+  +-----------+  |
|  |   Food    |  |   Water   |  |  Fasting  |  |   Cycle   |  |
|  |  1,850 cal|  |   1.8L    |  |   14:22   |  |   Day 12  |  |
|  +-----------+  +-----------+  +-----------+  +-----------+  |
|  +-----------+  +-----------+  +-----------+  +-----------+  |
|  | Screen    |  | Family    |  | Cheers    |  | Coach     |  |
|  |  Time     |  | Challenge |  |           |  |           |  |
|  |   45m     |  | You: 12,400|  |           |  |           |  |
|  +-----------+  +-----------+  +-----------+  +-----------+  |
+---------------------------------------------------------------+
|  [Summary] [Challenges] [Calendar] [More]                     |
+---------------------------------------------------------------+
```

### 3.7 Desktop dashboard (1200+ px) - light mode

```
+-----------------------------------------------------------------------+
|  Health                                               [Profile] [S] |
+-----------------------------------------------------------------------+
|  Pinned                                                        [Edit] |
+-----------------------------------------------------------------------+
|  +-----------+  +-----------+  +-----------+  +-----------+  +--+  |
|  |   Rings   |  |   Steps   |  |  Active   |  |   Sleep   |  |  |  |
|  |    O 85%  |  |   8,234   |  |  Minutes  |  |    84     |  |  |  |
|  +-----------+  +-----------+  |   150/wk  |  +-----------+  |  |  |
|  +-----------+  +-----------+  +-----------+  +-----------+  |  |  |
|  |   Food    |  |   Water   |  |  Fasting  |  |   Cycle   |  |  |  |
|  |  1,850 cal|  |   1.8L    |  |   14:22   |  |   Day 12  |  |  |  |
|  +-----------+  +-----------+  +-----------+  +-----------+  |  |  |
|  +-----------+  +-----------+  +-----------+  +-----------+  |  |  |
|  | Screen    |  | Family    |  | Cheers    |  | Coach     |  |  |  |
|  |  Time     |  | Challenge |  |           |  |           |  |  |  |
|  |   45m     |  | You: 12,400|  |           |  |           |  |  |  |
|  +-----------+  +-----------+  +-----------+  +-----------+  |  |  |
+-----------------------------------------------------------------------+
|  [Summary] [Challenges] [Calendar] [More]                       |  |  |
+-----------------------------------------------------------------------+  |  |
|  Weekly Trend (Steps)                                               |  |  |
|  | | | | | | | | | | | | | | | | | | | | | | | |                     |  |  |
|  +-----------------------------------------------------------------+  |  |
|  |  Recent Activity                                                  |  |  |
|  |  ------------------------------------------------------------   |  |  |
|  |  [icon] Walk 3,200 steps  Mon 09:00                           |  |  |
|  |  [icon] Run 5,100 steps  Mon 17:30                            |  |  |
|  |  [icon] Run 12,400 steps  Tue 08:15                           |  |  |
|  +-----------------------------------------------------------------+  |  |
+-----------------------------------------------------------------------+
```

## 4. Feature Inventory Table

Full inventory from the current Health app, mapped to the new design. Nothing is lost.

| # | Feature | Current location | New design location | Status |
|---|---------|------------------|---------------------|--------|
| 1 | Health tabs (today/fitness/sleep/nutrition/health) | Health.tsx HealthTabs | Dashboard replaces Today tab; Fitness/Sleep/Nutrition/Health become detail pages | Kept, reorganised |
| 2 | Readiness score | HealthToday | HealthTodayWidget + detail page | Kept |
| 3 | Sleep last night | HealthToday | Sleep card + Sleep detail page | Kept |
| 4 | Food/water/steps cards | HealthToday | Food, Water, Steps cards on dashboard | Kept |
| 5 | Meals card (dinner tonight) | HealthToday | Nutrition detail page | Kept |
| 6 | Morning check-in (energy/mood/soreness) | HealthToday | HealthTodayWidget + detail page | Kept |
| 7 | Share-my-day to chat sheet | HealthToday | Share action on detail pages | Kept |
| 8 | Profile-setup prompt | HealthToday | Profile detail page | Kept |
| 9 | SharedWithYouCard | HealthToday | SharedWithYou card on dashboard | Kept |
| 10 | DigitalWellbeingCard | HealthToday (always) | Screen Time card on dashboard | Kept |
| 11 | GuardianLink | HealthToday | Profile > Family sharing | Kept |
| 12 | ActivityRings | HealthFitness | Rings card on dashboard + HealthRingsWidget | Kept |
| 13 | StepHistoryChart | HealthFitness | Steps detail page | Kept |
| 14 | StepHourChart | HealthFitness | Steps detail page | Kept |
| 15 | StepRangeSelector (D/W/M/3M/Y) | HealthFitness | All detail pages | Kept |
| 16 | MetricDetailCards | HealthFitness | Per-metric detail pages | Kept |
| 17 | EventTimeline | HealthFitness | Detail page Events section | Kept |
| 18 | StepsCard | HealthFitness | Steps card + detail page | Kept |
| 19 | ActiveWorkoutRow | HealthFitness | Active workout detail page | Kept |
| 20 | ElapsedTimer | HealthFitness | Active workout detail page | Kept |
| 21 | TrendsPanel | HealthFitness | Trends tab | Kept |
| 22 | WorkoutCard | HealthFitness | Workout detail page | Kept |
| 23 | AchievementsPanel | HealthFitness | Achievements detail page | Kept |
| 24 | FamilyActivityCard | HealthFitness | Family Challenge card | Kept |
| 25 | HealthSleep (last night score, hand-log, recent nights) | HealthSleep tab | Sleep card + Sleep detail page | Kept |
| 26 | HealthNutrition (food add 5 modes, meals, macros, density bands, kid mode, OpenFoodFacts, USDA FDC) | HealthNutrition tab | Nutrition card + Nutrition detail page | Kept |
| 27 | HealthProfilePanel (profile fields, metric switches, measurements, family sharing, export) | Health tab | Profile detail page | Kept |
| 28 | HealthCycle (period log, symptoms, settings, guardian, sharing) | Health tab | Cycle card + Cycle detail page | Kept |
| 29 | HealthConnectCard (Android: sleep, HR, HRV, weight, exercise, distance; NOT steps) | Health tab | Profile > Integrations > Health Connect | Kept |
| 30 | HealthConnectCard.java | Android | Android Health Connect integration | Kept |
| 31 | HealthTodayWidget.java | Android | Android HealthTodayWidget | Kept |
| 32 | CheersCard | Today tab | Cheers card (hidden by default, addable in edit) | Kept |
| 33 | CoachCard | Today tab | Coach card (hidden by default, addable in edit) | Kept |
| 34 | FastingCard | Today tab | Fasting card + Fasting detail page | Kept |
| 35 | FastingGuide | Today tab | Fasting detail page > Guide | Kept |
| 36 | FamilyChallengeCard | Today tab | Family Challenge card + detail page | Kept |
| 37 | ActiveMinutesCard | Today tab | Active Minutes card + detail page | Kept |
| 38 | StreaksCard | Today tab | Streaks card (hidden by default, addable in edit) | Kept |
| 39 | MicroLessonCard | Today tab | Micro Lesson card (hidden by default, addable in edit) | Kept |
| 40 | JarvisUseCard | Today tab | Jarvis Use card (hidden by default, addable in edit) | Kept |
| 41 | WeeklyDigestCard | Today tab | Weekly Digest card (hidden by default, addable in edit) | Kept |
| 42 | HealthActivityWidget.tsx | Dashboard widget | HealthActivityWidget | Kept |
| 43 | HealthTodayWidget.tsx | Dashboard widget | HealthTodayWidget | Kept |
| 44 | WidgetCard.tsx | Widget base | WidgetCard | Kept |
| 45 | HealthWidget.java | Android widget | Android HealthWidget | Kept |
| 46 | ScreenTimeCard | Today tab | Screen Time card + detail page | Kept |
| 47 | PhoneProtectionCard | Today tab | Profile > Device protection | Kept |
| 48 | EarnTimeControls | Today tab | Profile > Earn Time | Kept |
| 49 | OfflineCodeSetting | Today tab | Profile > Security | Kept |
| 50 | SuggestionLanesControls | Today tab | Profile > Suggestions | Kept |
| 51 | UsageTiles | Today tab | Screen Time detail page | Kept |

### Improvements (additive, nothing removed)

- Better charts: day/week/month/3-month/year range on every detail page (StepRangeSelector extended to all metrics)
- Goals: editable per-metric targets with progress bars (borrowed from Google Fit weekly target)
- Trends: TrendsPanel expanded to all metrics with plain-language insights (borrowed from Strava Athlete Intelligence, Garmin plain-language)
- Insights: insight cards under each metric (borrowed from Google Fit Insights, Apple Health highlights)
- Edit mode: reorder, hide, resize cards (borrowed from Apple Health Edit, Garmin personalize home screen)
- Dashboard widgets: new HealthRingsWidget, HealthSleepWidget, HealthNutritionWidget, HealthCycleWidget, HealthFamilyWidget
- Android widgets: new HealthRingsWidget.java, HealthSleepWidget.java

## 5. Component Plan

### Reused (no changes)
- WidgetCard.tsx (base with error boundary, expand, settings, retry)
- ActivityRings (shared component, page size + widget compact 72px)
- StepHistoryChart, StepHourChart, StepRangeSelector, MetricHistoryChart
- HealthConnectCard, HealthConnectCard.java
- HealthTodayWidget.java, HealthWidget.java

### Restyled (visual refresh only, same logic)
- HealthTabs (5 tabs - keep, maybe relabel Today as Dashboard)
- HealthToday (becomes Dashboard with customisable grid)
- HealthSleep, HealthNutrition, HealthProfilePanel, HealthCycle (detail pages)
- HealthActivityWidget.tsx, HealthTodayWidget.tsx (restyled to match new card design)

### Split
- HealthToday split into: Dashboard (grid container) + individual metric card components
- MetricDetailCards split into per-metric detail page components (StepsDetail, SleepDetail, etc.)

### Added
- DashboardGrid (customisable grid, edit mode, reorder/hide/resize)
- MetricCard (base card: ring or progress bar, big number, label, sparkline)
- RingsCard, StepsCard, ActiveMinutesCard, SleepCard, FoodCard, WaterCard, FastingCard, CycleCard, ScreenTimeCard, FamilyChallengeCard (each taps to detail)
- StepsDetailPage, SleepDetailPage, NutritionDetailPage, etc. (day/week/month charts + event timeline)
- EditModeOverlay (reorder, hide, resize, done)
- HealthRingsWidget.tsx, HealthSleepWidget.tsx, HealthNutritionWidget.tsx, HealthCycleWidget.tsx, HealthFamilyWidget.tsx
- HealthRingsWidget.java, HealthSleepWidget.java (Android)

### Data or API changes
- Prefer none. The existing services/health backend (profile, cycle, sleep, metrics batch, food, cheers, challenges, goals, weekly, streaks, scoring, preferences, recipe_estimate, export) serves all needed data.
- Manual metric ingestion open door with external_id dedup already exists - no new endpoints needed.
- No data model changes required.

### Tests to add
- Unit tests for DashboardGrid (reorder, hide, resize persist)
- Unit tests for each MetricCard (renders correct value, taps to detail)
- Widget snapshot tests for HealthActivityWidget, HealthTodayWidget, new widgets
- Android widget unit tests (HealthWidget, HealthTodayWidget, new widgets)
- Backend: no new tests needed (no API changes)

## 6. Implementation Phases

Each phase is small enough for one agent job, ships working code, and produces no half-built screens. Order matters: foundational pieces first.

Phase 1: Design doc (this document) - verify and commit only.
Phase 2: DashboardGrid + MetricCard base + EditModeOverlay (grid container, reorder/hide/resize, persists to preferences). Ships: empty dashboard grid in edit mode.
Phase 3: RingsCard + StepsCard (reuse ActivityRings + StepHistoryChart). Ships: Rings and Steps cards on dashboard, tap to existing detail pages.
Phase 4: ActiveMinutesCard + SleepCard (weekly target bar + sleep score). Ships: Active Minutes and Sleep cards on dashboard.
Phase 5: FoodCard + WaterCard + FastingCard + CycleCard + ScreenTimeCard + FamilyChallengeCard. Ships: remaining metric cards on dashboard.
Phase 6: StepsDetailPage + SleepDetailPage (day/week/month charts + event timeline). Ships: tap-through detail for Steps and Sleep.
Phase 7: NutritionDetailPage + CycleDetailPage + FastingDetailPage + ScreenTimeDetailPage + FamilyChallengeDetailPage. Ships: tap-through detail for remaining metrics.
Phase 8: New dashboard widgets (HealthRingsWidget, HealthSleepWidget, HealthNutritionWidget, HealthCycleWidget, HealthFamilyWidget). Ships: Jarvis dashboard widgets.
Phase 9: Android widgets (HealthRingsWidget.java, HealthSleepWidget.java). Ships: Android home-screen widgets.
Phase 10: Dark mode + tablet/desktop grid layouts. Ships: dark theme and multi-column tablet/desktop dashboard.

## 7. Verify

Run: python3 scripts/check_text_chars.py

Commit: one commit "Health: redesign research and plan" containing only docs/design/HEALTH_REDESIGN.md, author JMiahMan <jeremiah@sumemail.com>, no Co-Authored-By. Do NOT push.

## Summary

Screenshot count: 49 screenshots across 8 apps
Screenshot folder: /Users/jeremiahsummers/Code/design-refs/health/ (outside repo, never committed)
SOURCES.md: /Users/jeremiahsummers/Code/design-refs/health/SOURCES.md

Phase list:
1. Design doc (this document)
2. DashboardGrid + MetricCard base + EditModeOverlay
3. RingsCard + StepsCard
4. ActiveMinutesCard + SleepCard
5. FoodCard + WaterCard + FastingCard + CycleCard + ScreenTimeCard + FamilyChallengeCard
6. StepsDetailPage + SleepDetailPage
7. NutritionDetailPage + CycleDetailPage + FastingDetailPage + ScreenTimeDetailPage + FamilyChallengeDetailPage
8. New dashboard widgets (HealthRingsWidget, HealthSleepWidget, HealthNutritionWidget, HealthCycleWidget, HealthFamilyWidget)
9. Android widgets (HealthRingsWidget.java, HealthSleepWidget.java)
10. Dark mode + tablet/desktop grid layouts
