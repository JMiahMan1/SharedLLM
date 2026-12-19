# Cycle Tracker: Period Tracker Research and Cycle Sub-page Plan

Branch: feat/cycle-tracker
Base: microservices
Phase: DESIGN DOC ONLY. This phase produces a design document. No app code is changed in this phase.

Status: DESIGN DOC ONLY. Verify and commit only.

> **Historical design record (re-verified 2026-12-18).** All nine phases of this
> plan were implemented: the cycle tracker lives at `/cycle` (App.tsx; the older
> `/fitness/cycle` links keep working through the metric-detail wildcard), with
> `services/health/cycle.py`, `CycleCard.tsx`, partner support in
> `services/gateway/beloved.py`, and tests `test_cycle.py`,
> `test_cycle_recording.py` and `CycleTracker.test.tsx`. Fertile windows are
> deliberately not predicted. The current behavior is documented in
> [../HEALTH_HUB.md](../HEALTH_HUB.md); route references to `/fitness/cycle`
> below mean `/cycle`.

## 0. User request (verbatim)

"make sure we still have a Period Tracker in Health for females, please have a opencode model research the highest rated period trackers across android and apple and learn from their interfaces and features and incorporate that into health (maybe a sub page) only viewable to those who select female in health and are over 10 Years old"

Added requirements (verbatim):
1. "there should be health advice though for different stages of the cycle even suggestions when it comes to food, the husband needs to get suggestions from wifes cycle data as well for encouragement and support"

## 1. Research summary

Screenshots: none collected this run. Apple's App Store CDN blocks direct screenshot hotlinking (404 JSON for every is1-ssl.mzstatic.com image URL tried, with and without a referer), and SearXNG image search returned no usable app screenshots. Research below is from public store pages, vendor support pages and two comparison/review articles collected 2026-12-02 via the household SearXNG and direct fetch. Sources, ratings and URLs are listed in /Users/jeremiahsummers/Code/design-refs/cycle/SOURCES.md (outside the repo, never committed).

Apps researched:
- Flo (iOS, Android) - Best Overall, 4.7 App Store (~2M ratings), 5.22M Google Play reviews - Free + $9.99/mo Premium
- Clue (iOS, Android) - Best Free / Evidence-based, 4.5 Google Play - Free + $5.99/mo Clue Plus
- Drip (iOS, Android) - Best for Privacy, 4.5/5 review aggregate - $2.99 one-time
- Period Calendar (iOS, Android) - Best Simple, 4.4/5 - Free + ads
- Glow (iOS, Android) - Best for Fertility, 4.3/5 - Free + Premium
- Ovia (iOS, Android) - Best Health Integration, 4.2/5 - Free + Premium
- Spot On (iOS, Android) - Best for Teens, 4.1/5 - Free, no upsell (Planned Parenthood)
- My Calendar (iOS, Android) - Best Basic Free, 3.9/5 - Free
- Eve by Glow (iOS, Android) - Best Lifestyle, 3.8/5 - Free + Premium
- Cycles (iOS only) - Best Apple Ecosystem, 3.7/5 - Paid
- Natural Cycles (iOS, Android) - Best for Natural Family Planning, 3.6/5 - $9.99/mo or $89.99/yr, FDA-cleared contraceptive
- Apple Health Cycle Tracking (iOS) - native, free, no separate account, encrypted on-device
- Samsung Health Cycle Tracking (Android) - native, free, works with Galaxy Watch
- Euki (iOS, Android) - free, private, open-source, privacy-first

### Patterns observed across the best period trackers

Layout:
- Calendar-first home: month grid with period days coloured, today highlighted, phase badge (period / follicular / ovulation / luteal) next to "cycle day N"
- Today view at top: current phase, cycle day, days until next period, "log today" entry point
- Quick-log sheet: flow, symptoms (cramps, headache, bloating, acne, breast tenderness, fatigue, cravings, backache, nausea, poor sleep, mood changes), mood 1-5, energy 1-5, BBT temperature, ovulation test, note
- Predictions with confidence: "estimated", next period date, days until, disclaimer "calendar estimate, not a diagnosis, not contraception"
- Fertile window / ovulation estimate: present in most apps, always framed as an estimate and NOT contraception; Natural Cycles is the exception (FDA-cleared, green/red days, daily basal temperature)
- Insights + history charts: cycle length over time, period history list, average cycle/period length
- Reminders: "log your period", "period likely in N days", ovulation (off by default)
- Settings: average cycle length, average period length, notifications, sharing, export/delete, password lock (Drip)
- Teen-friendly education: Spot On (Planned Parenthood) - simple, age-appropriate, no fertility framing, anonymous Q&A
- Privacy: local-first / offline (Drip, Euki), on-device encryption (Apple Health), opt-in sharing only, export and delete

### What reviewers complain about (Unstar.app, six most-downloaded apps, 1-3 star reviews)

- Privacy and data-sharing fears: 28% of complaints (subpoenas, advertisers, post-Dobbs distrust, "why does a period app need my location")
- Prediction accuracy: 19% (algorithms overshoot for PCOS, perimenopause, postpartum, post-pill; "logged 3 cycles, still showing default 28 days")
- Subscription / paywall aggressiveness: 16% (features moved behind paywall mid-cycle; "$80 per year for a calendar")
- Symptom / mood logging UI: 12% (too many taps to log, no custom symptoms, history buried)
- Notification spam: 10% (wellness articles, horoscopes, fertility ads)
- App crashes and sync bugs: 8% (lost years of history, Watch sync stopped)

### What to borrow from each app and why

Jarvis keeps its own look, name, icons and colours. No logos, brand names, trademarked icon shapes or copied assets in the app. Patterns only.

| From | Pattern | Why borrow |
| --- | --- | --- |
| Flo | Phase badge + cycle day + days-until-next-period at top of today view | Clear at-a-glance state users check daily |
| Clue | Clean, gender-neutral, evidence-based design; no pink/flower stereotypes | Matches Jarvis's clinical-but-friendly health tone |
| Clue / Ovia | Symptom + mood + energy + BBT + ovulation test + note daily log | Covers everything the existing HealthCycle panel already logs |
| Natural Cycles / Clue | Explicit "estimate, not contraception, not a diagnosis" disclaimer | Keeps Jarvis honest about calendar predictions |
| Apple Health / Samsung Health | On-device, encrypted, no separate account, minimal data exposure | Matches Jarvis's privacy-first model |
| Drip / Euki | Local-first, offline-capable, opt-in sharing only, export + delete | Strong privacy story for sensitive cycle data |
| Spot On | Gentle, age-appropriate education for teens; no fertility features for minors | Needed for the 11-15 age band |
| All | Calendar month view with period days coloured | Familiar, expected interaction |
| All | "Period likely in N days" reminder | Helpful, low-stakes nudge |
| Unstar.app complaints | Avoid paywall creep, aggressive notifications, data-selling framing | Guides what NOT to build |

## 2. New information architecture

Health lives at `/fitness` (route `/health` redirects to `/fitness`). The Cycle sub-page is a detail page of the Cycle metric, reachable from:
- the Cycle card on the Health dashboard (existing `HealthCycle` panel / new `CycleCard`), and
- the Health tab navigation.

Route: `/fitness/cycle` (phone-first; tablet and desktop variants below).

The Cycle sub-page contains: today view, calendar, quick log, predictions, insights/history, reminders and settings.

The Beloved "Support" view lives inside Beloved at the couple's private chat route (`/api/private-chat/chats/{token}/beloved`), section `support`, reachable only by the husband (father role) of a Beloved couple, and only when the wife (mother role) has opted in to cycle support sharing. See section 6.

## 3. Layouts and wireframes

All layouts are mobile-first: phone (360 to 430 px), tablet (768+ px), desktop (1200+ px). Light and dark modes supported. Box-drawing characters are used only in wireframes (allowed by check_text_chars.py).

### 3.1 Phone Cycle sub-page - today view (light mode)

```
+-------------------------------------------+
|  Cycle              [Back] [Settings]     |
+-------------------------------------------+
|  Private: only you, plus anyone you       |
|  explicitly share with.                   |
+-------------------------------------------+
|  Period                                   |
|  Cycle day 5                              |
|  Next period in 19 days                   |
+-------------------------------------------+
|  [Log today]                              |
+-------------------------------------------+
|  Health advice - period                   |
|  - Rest and hydrate; warmth often helps   |
|  - Iron-rich foods (leafy greens, beans)  |
|  - See a clinician if bleeding is very    |
|    heavy or pain is severe                |
+-------------------------------------------+
|  Calendar                                 |
|  S  S  M  T  W  T  F                      |
|  [ .  .  .  #  #  #  .  ]  (## = period)  |
+-------------------------------------------+
|  [Summary] [Challenges] [Calendar] [More] |
+-------------------------------------------+
```

### 3.2 Phone Cycle sub-page - today view (dark mode)

Same structure, dark surface, rose accent for the phase badge and the "Log today" button.

### 3.3 Phone Cycle sub-page - calendar (light mode)

```
+-------------------------------------------+
|  Cycle calendar         [Back] [Settings] |
+-------------------------------------------+
|  October 2026                             |
+-------------------------------------------+
|  S  S  M  T  W  T  F                      |
|  .  .  .  .  .  1  2                      |
|  3  4  5  6  7  8  9                      |
|  ## ## ## .  .  .  .   (## = period day)  |
|  .  .  .  .  .  .  .                      |
|  .  .  .  .  .  .  .                      |
|  .  .  .  .  .  .  .                      |
|  .  .  .  .  .  .  .                      |
+-------------------------------------------+
|  [D] [W] [M]                              |
+-------------------------------------------+
|  [Summary] [Challenges] [Calendar] [More] |
+-------------------------------------------+
```

### 3.4 Phone Cycle sub-page - quick log (light mode)

```
+-------------------------------------------+
|  Log today                [Back] [Save]   |
+-------------------------------------------+
|  How does today feel?                     |
|  [cramps] [headache] [bloating] [mood..]  |
+-------------------------------------------+
|  Mood   [1 2 3 4 5 -]                     |
|  Energy [1 2 3 4 5 -]                     |
|  Temp C [_._]   Ovulation [ - ]           |
|  Note   [Anything worth remembering ....] |
+-------------------------------------------+
|  [Save day]  [Remove]                     |
+-------------------------------------------+
|  [Summary] [Challenges] [Calendar] [More] |
+-------------------------------------------+
```

### 3.5 Phone Cycle sub-page - predictions + insights (light mode)

```
+-------------------------------------------+
|  Predictions         [Back] [Settings]    |
+-------------------------------------------+
|  Estimated phase: Luteal                  |
|  Next period: Oct 28 (in 6 days)          |
|  Confidence: medium                       |
|  Estimates only, based on logged dates.   |
|  This is a calendar aid, not a diagnosis, |
|  and not contraception.                   |
+-------------------------------------------+
|  Insights                                 |
|  - Average cycle: 28 days (3 logged)      |
|  - Average period: 5 days                 |
|  - Cycles vary within ~3 days             |
+-------------------------------------------+
|  Fertile window (off by default)          |
|  [ ] Show fertile window                  |
|  Not contraception.                       |
+-------------------------------------------+
|  [Summary] [Challenges] [Calendar] [More] |
+-------------------------------------------+
```

### 3.6 Phone Cycle sub-page - reminders + settings (light mode)

```
+-------------------------------------------+
|  Settings             [Back] [Save]       |
+-------------------------------------------+
|  Average cycle (days) [28] 15-90          |
|  Average period (days) [5]   1-20         |
+-------------------------------------------+
|  Reminders                                  |
|  [x] Period likely in 2 days                |
|  [x] Log today                              |
+-------------------------------------------+
|  Sharing                                    |
|  Off by default. A shared person sees only  |
|  the current phase and next-period estimate |
|  (never symptoms, flow or notes).           |
+-------------------------------------------+
|  Teen mode (11-15): gentle education,       |
|  no fertility/ovulation features            |
+-------------------------------------------+
|  [Export] [Delete all data]                 |
+-------------------------------------------+
|  [Summary] [Challenges] [Calendar] [More] |
+-------------------------------------------+
```

### 3.7 Phone Cycle sub-page - health advice per phase (light mode)

```
+-------------------------------------------+
|  Cycle              [Back] [Settings]     |
+-------------------------------------------+
|  Phase: Luteal (before your period)       |
|  Cycle day 22                             |
+-------------------------------------------+
|  Energy & exercise                        |
|  - Energy often dips; take the lower-     |
|    effort option and share the load       |
|  - Gentle movement (walk, yoga) if you    |
|    feel up to it                          |
+-------------------------------------------+
|  Sleep & hydration                        |
|  - Protect wind-down time; sleep matters  |
|    more this week                         |
|  - Drink water regularly                  |
+-------------------------------------------+
|  Food suggestions                         |
|  - Magnesium + complex carbs (oats, nuts) |
|  - May help with cravings and mood        |
+-------------------------------------------+
|  Common symptoms & comfort                |
|  - Bloating, breast tenderness, mood      |
|  - Warmth and a hot drink often help      |
+-------------------------------------------+
|  When to see a clinician                  |
|  - Very heavy bleeding, severe pain,      |
|    or cycles that stay irregular          |
|  - The app does not diagnose              |
+-------------------------------------------+
|  [Summary] [Challenges] [Calendar] [More] |
+-------------------------------------------+
```

### 3.8 Tablet Cycle sub-page (light mode)

```
+---------------------------------------------------------------+
|  Cycle                                    [Back] [Settings]   |
+---------------------------------------------------------------+
|  Private: only you, plus anyone you explicitly share with.   |
+---------------------------------------------------------------+
|  +----------------------+  +--------------------------+       |
|  |   Period             |  |   Cycle day 5            |       |
|  |   Next period in 19  |  |   Health advice: period  |       |
|  |   days               |  |   [food / rest / clinic] |       |
|  +----------------------+  +--------------------------+       |
|                                                               |
|  +----------------------+  +--------------------------+       |
|  |   Quick log today    |  |   Calendar (Oct 2026)    |       |
|  |   [flow][symptoms].. |  |   S S M T W T F .. ## .. |       |
|  +----------------------+  +--------------------------+       |
|                                                               |
|  +----------------------+  +--------------------------+       |
|  |   Predictions        |  |   Insights / history     |       |
|  |   Luteal, medium     |  |   Avg cycle 28 days      |       |
|  |   confidence         |  |   [chart]                |       |
|  +----------------------+  +--------------------------+       |
+---------------------------------------------------------------+
|  [Summary] [Challenges] [Calendar] [More]                     |
+---------------------------------------------------------------+
```

### 3.9 Desktop Cycle sub-page (light mode)

Same as tablet but with a wider insight/history panel and a side navigation that keeps the Cycle sub-page reachable from the Health tab; the calendar and predictions sit side by side, with health advice in a full-width band below.

## 4. Feature inventory table

Full inventory of existing cycle features, mapped to the new design. Nothing is lost.

| # | Feature | Current location | New design location | Status |
|---|---------|------------------|---------------------|--------|
| 1 | Cycle tracking shown only when profile sex = Female | `main.py:_cycle_applicable` | Cycle sub-page + card, visibility rule (server + UI) | Kept |
| 2 | Applicable false + reason for male/unspecified profiles | `main.py:_cycle_hidden_reason` | Same, on Cycle card/sub-page | Kept |
| 3 | Over-10 (age 11+) visibility | NEW (this design) | Enforced server-side + UI-hidden | Added |
| 4 | Cycle data private to the person; never to family/parents/admins | existing sharing model | Kept exactly; listed in section 5 | Kept |
| 5 | Existing opt-in sharing rules unchanged | `main.py` health share endpoints | Kept exactly | Kept |
| 6 | Period log (start/end day, flow, note) | `HealthCycle.tsx` Log a period | Cycle sub-page: quick log + calendar | Kept |
| 7 | Daily symptom log (symptoms, mood, energy, BBT, ovulation test, note) | `HealthCycle.tsx` LogEditor | Cycle sub-page: quick log | Kept |
| 8 | Cycle settings (average cycle length, average period length) | `HealthCycle.tsx` Cycle settings | Cycle sub-page: settings | Kept |
| 9 | Phase estimate (menstrual/follicular/ovulation/luteal/late/unknown) | `cycle.py:summarize` | Cycle sub-page: today view + predictions | Kept |
| 10 | Cycle day, next period, days until next period | `cycle.py:summarize` | Cycle sub-page: today view | Kept |
| 11 | Confidence level + irregularity flag | `cycle.py:summarize` | Cycle sub-page: predictions | Kept |
| 12 | Disclaimer "Estimates only, based on logged dates" | `cycle.py:DISCLAIMER` | Every prediction screen | Kept |
| 13 | "Not a diagnosis, not contraception" | `cycle.py` module docstring + detail text | Every prediction screen | Kept |
| 14 | Period history list (last 12) | `HealthCycle.tsx` period list | Cycle sub-page: calendar + history | Kept |
| 15 | Guardian (mother/trusted adult) for minors | `HealthCycle.tsx` guardian select | Cycle sub-page: settings | Kept |
| 16 | Minor sharing limited to one designated guardian | `main.py` share endpoints | Kept exactly | Kept |
| 17 | Adult may share phase summary with any family member (incl. husband) | `main.py` health share | Kept exactly | Kept |
| 18 | Shared viewer sees only phase + next-period estimate | `HealthCycle.tsx` sharing text | Kept exactly | Kept |
| 19 | Cycle export included in owner's own export | `main.py` export | Kept exactly | Kept |
| 20 | Cycle not in family notices / event journal / Jarvis answers to others | existing behavior | Kept exactly | Kept |
| 21 | Period predictions off until at least one period logged | `cycle.py:summarize` `_empty` | Same | Kept |
| 22 | `partner_support` tips keyed by phase | `cycle.py:PARTNER_SUPPORT` | Beloved Support view (husband), section 6 | Reused |
| 23 | New: health advice per phase (energy, sleep, hydration, food, symptoms, clinician) | NEW | Cycle sub-page: health advice band | Added |
| 24 | New: food suggestions linked to Jarvis Nutrition logging + Recipes | NEW | Cycle sub-page: health advice band | Added |
| 25 | New: Beloved Support view for the husband (wife opts in, off by default) | NEW | Beloved section `support` | Added |

### Improvements (additive, nothing removed)

- Health advice per cycle phase with food suggestions, linked to Nutrition logging and Recipes (section 5)
- Beloved Support view for the husband, opt-in by the wife, content-free notices (section 6)
- Teen mode (11-15): gentle education, no fertility/ovulation unless adult turns it on
- Calendar month view and insights/history charts on the sub-page (the existing panel is compact; the sub-page expands it)
- Reminders (period likely in N days, log today)

## 5. Phase guidance - health advice per cycle stage

For each phase (menstrual, follicular, ovulatory, luteal, plus late/irregular), the Cycle page shows short health advice:
- energy and exercise suggestions
- sleep and hydration
- food suggestions (linked to Jarvis Nutrition logging and Recipes where a matching recipe exists)
- common symptoms and comfort measures
- when to see a clinician (never a diagnosis)

Every piece of advice carries a confidence note: "well supported" (ACOG / NHS / Mayo Clinic / peer-reviewed) or "may help" (softer guidance). Teens (11 to 17) get age-appropriate wording. Sources are indicative starting points for implementation; the implementer must verify each citation against the current source before shipping.

### Menstrual (period)
- Energy & exercise: Energy is often lower; rest is fine, gentle movement (walking, stretching) if you feel up to it. (Well supported: ACOG notes light activity can help cramps.)
- Sleep & hydration: Prioritise sleep; drink water regularly.
- Food: Iron-rich foods (leafy greens, beans, lentils, red meat) to replace iron lost in bleeding; vitamin C (citrus, peppers) helps iron absorption. (Well supported: NHS on iron deficiency and diet.) Linked to Nutrition logging + Recipes (iron-rich recipes).
- Symptoms & comfort: Cramps, bloating, breast tenderness, fatigue. Warmth (heat pad, hot drink) often helps. (Well supported: NHS/Mayo Clinic on period pain and heat.)
- See a clinician if: very heavy bleeding (soaking through protection every hour for several hours), severe pain, or periods that stop suddenly. (Well supported: NHS/ACOG guidance on when to seek care.)
- Teens 11-17: "Your period is a normal part of growing up. It's okay to rest and use warmth for cramps. Tell a trusted adult if bleeding is very heavy or pain is bad."

### Follicular (after the period, before ovulation)
- Energy & exercise: Energy is often rising; a good window for plans and activity. (May help - commonly reported; not a rule for everyone.)
- Sleep & hydration: Keep regular sleep and water.
- Food: Balanced meals; no specific requirement. (Soft guidance.)
- Symptoms & comfort: Often feeling better; energy returning.
- See a clinician if: bleeding between periods, or cycles that stay very short/long.
- Teens 11-17: "Energy often picks up after your period - a good time for the things you enjoy."

### Ovulatory (around estimated ovulation)
- Energy & exercise: Many people feel most social and energetic now. (May help.)
- Sleep & hydration: Keep regular sleep and water.
- Food: No specific requirement; balanced meals. (Soft guidance.)
- Symptoms & comfort: Some notice twinges or discomfort around ovulation; a gentler plan and a check-in help. (May help.)
- Adults only: ovulation/fertile window estimate is off by default; only shown if an adult turns it on, labelled "estimate, not contraception."
- See a clinician if: severe ovulation pain.
- Teens 11-17: age-appropriate, gentle wording; no fertility content.

### Luteal (before the next period)
- Energy & exercise: Energy and patience often dip; take the lower-effort option, share the load. (May help.)
- Sleep & hydration: Protect wind-down time; sleep and routine matter more this week.
- Food: Magnesium (nuts, seeds, leafy greens) and complex carbs (oats, wholegrains) may help with cravings and mood. (May help - commonly suggested; evidence is mixed.) Linked to Nutrition logging + Recipes.
- Symptoms & comfort: Bloating, breast tenderness, mood changes, cravings, poor sleep. Warmth and rest help.
- See a clinician if: mood changes feel unmanageable or symptoms severely disrupt life.
- Teens 11-17: "Some people feel more tired or moody before their period - that's normal. Rest and warmth help."

### Late / irregular (period later than expected)
- Energy & exercise: No specific advice; rest as needed.
- Sleep & hydration: Keep regular routines.
- Food: No specific requirement.
- Symptoms & comfort: None specific.
- See a clinician if: the period stays late, cycles stay irregular, or you are worried. The app does not diagnose. (Well supported: ACOG on irregular cycles.)
- Confidence: irregular cycles are flagged as low confidence and treated as a wide estimate.

Sources to verify at implementation: ACOG (menstrual cycle, irregular bleeding), NHS (periods, period pain, iron in diet), Mayo Clinic (menstrual cycle, period pain), peer-reviewed reviews on cycle-synced nutrition. Tag each claim as well supported or may help in the UI.

## 6. Husband support through Beloved

Beloved (`services/gateway/beloved.py`) is the married couple's private page inside the parents' private chat: only the one father and one mother, notices to the other spouse carry no content, never visible to children/other family/admins/the event journal.

A "Support" view is added to Beloved for the husband:
- Fed by the wife's cycle data ONLY if she turns it on. Off by default. She can pause or stop any time. It stops automatically if she is not one of the Beloved couple.
- Shows the current phase in gentle words and practical encouragement and support suggestions for that phase:
  - help to offer (a meal, a chore, the school run),
  - a meal or treat to make (with a recipe link to Jarvis Recipes/Nutrition),
  - patience and kindness notes,
  - date ideas that suit her energy,
  - reminders like "her period is likely in 2 days".
- Never shows her raw logs, symptoms or notes unless she chooses each item to share (existing explicit opt-in sharing keeps this rule exactly).
- Never visible to children, other family members, admins or the event journal.
- Any notice to the husband is content-free, like other Beloved notices ("Sam is thinking of you" style, a nudge, no unread count).
- Reuses `cycle.partner_support(phase)` from `services/health/cycle.py` for the practical tips, keyed by phase.

The wife opts in from her Cycle sub-page settings (share with her Beloved husband). The husband sees the Support view only when the opt-in is on. If the wife turns it off, pauses, or leaves the Beloved couple, the Support view stops showing and no new notices are sent.

## 7. Privacy section

### Visibility rule (server + UI)
Only people whose Health profile sex is Female AND who are over 10 years old see the Cycle card, the Cycle sub-page, its navigation and its data.
- "Over 10" means age 11 or older by birth year (`date.today().year - birth_year >= 11`), per the user's instruction. A missing birth year means not eligible until set.
- Enforced on the SERVER: the cycle endpoints refuse and return nothing otherwise (`applicable: false`, no cycle data).
- Enforced in the UI: hidden, not just disabled.
- Age 11-15: gentle education, no fertility/ovulation features unless the person is an adult and turns them on.

### Data privacy
- Cycle data is private to the person.
- Never shown to other family members, parents or admins.
- Never in family notices, the event journal, or Jarvis answers to anyone else.
- Existing opt-in sharing rules are kept exactly (listed below). A shared person sees only the current phase and next-period estimate, never symptoms, flow or notes. A minor can share only with their one designated mother/trusted adult. An adult may share with any family member (including a husband in Beloved, section 6).

### Existing sharing rules (kept exactly; nothing changed)

| Rule | Detail |
| --- | --- |
| Opt-in | Sharing is off by default; the owner turns it on. |
| Guardian-only for minors | A minor (under 18 by birth year, else kid_mode) may share cycle data only with their designated mother/trusted adult. |
| Adults may share with family | An adult may share the phase summary with any family member. |
| Shared content | A shared viewer sees only the current phase and next-period estimate - never symptoms, flow, BBT, notes or period history. |
| Revocable | The owner can stop sharing at any time; removing a viewer drops the share. |
| Disabled profile | If tracking is disabled, no data is shared. |
| Export | Cycle data is included in the owner's own data export. |
| No family exposure | Cycle data never appears in family notices, the event journal, or Jarvis answers to anyone else. |

### Husband support privacy (added)
- Wife's opt-in, off by default, pausable, stoppable anytime.
- Stops automatically if she is not one of the Beloved couple.
- Husband sees gentle phase words + support suggestions only; never raw logs/symptoms/notes unless she chooses each item to share.
- Notices to the husband are content-free (Beloved nudge), no unread count, never in the event journal.
- Never visible to children, other family members, admins.

## 8. Component plan

### Reused (no changes)
- `services/health/cycle.py` (cycle arithmetic, `summarize`, `partner_support`, DISCLAIMER, PARTNER_SUPPORT)
- Cycle endpoints in `services/health/main.py` (`/cycle`, `/cycle/settings`, `/cycle/periods`, `/cycle/logs`, health sharing)
- `services/ui/src/components/health/HealthCycle.tsx` (existing compact panel; kept as-is)
- `services/gateway/beloved.py` (Beloved store, routes, notices, prefs, activity)

### Restyled (visual refresh only, same logic)
- Health dashboard: add the Cycle card to the dashboard grid (visible only under the visibility rule)
- HealthCycle.tsx: keep; the sub-page is a new page that reuses the same API

### Added
- Cycle sub-page at `/fitness/cycle`: today view, calendar, quick log, predictions, insights/history, reminders, settings, health advice per phase
- Cycle card on dashboard (visibility-rule-gated)
- Beloved Support view (section `support`) for the husband, fed by wife's opt-in cycle data
- Health advice content per phase (energy, sleep, hydration, food, symptoms, clinician), with source tags
- Food suggestions linked to Jarvis Nutrition logging + Recipes
- Teen mode (11-15) gating on fertility/ovulation features

### Data or API changes
- Prefer none. The existing `services/health` backend serves all needed data.
- No new endpoints required for this design phase. The Beloved Support view reads the wife's phase via the existing health cycle summary (server-enforced) when she has opted in.

### Tests to add
- Unit tests for the visibility rule (female + age 11+; server refuses otherwise)
- Unit tests for phase advice content (per phase, teen vs adult)
- Beloved Support view tests (opt-in on/off, content-free notice, not visible outside the couple)
- No new backend tests needed if no API changes

## 9. Implementation phases

Each phase is small enough for one agent job, ships working code, and produces no half-built screens. Order matters: foundational pieces first.

Phase 1: Design doc (this document) - verify and commit only.
Phase 2: Server visibility rule - enforce female + age 11+ on cycle endpoints; return `applicable: false` / nothing otherwise; add birth-year age check. Ships: server-side gating.
Phase 3: UI visibility rule - hide Cycle card, sub-page navigation and data unless female + age 11+; hidden not disabled. Ships: UI gating.
Phase 4: Cycle sub-page - today view, calendar, quick log, predictions, insights/history, reminders, settings at `/fitness/cycle`. Ships: full sub-page for phone, light/dark.
Phase 5: Health advice per phase - energy, sleep, hydration, food, symptoms, clinician; source tags; teen vs adult wording; link to Nutrition + Recipes. Ships: advice band on the sub-page.
Phase 6: Beloved Support view - husband's opt-in section in Beloved, gentle phase words + support suggestions, content-free notices, off by default, stops if not in the couple. Ships: Support view.
Phase 7: Tablet + desktop layouts - multi-column tablet/desktop Cycle sub-page and Beloved Support view. Ships: tablet/desktop.
Phase 8: Dark mode polish + reminders (period likely in N days, log today). Ships: dark theme and reminders.
Phase 9: Tests + verify - unit tests for visibility, phase advice, Beloved Support; run check_text_chars.py. Ships: tested code.

## 10. Verify

Run: `python3 scripts/check_text_chars.py`

Commit: one commit "Health: period tracker research and Cycle sub-page plan" containing only `docs/design/CYCLE_TRACKER.md`, author `JMiahMan <jeremiah@sumemail.com>`, no Co-Authored-By. Do NOT push.

## Summary

Screenshot count: 0 collected this run (Apple's App Store CDN blocks direct screenshot hotlinking; SearXNG image search returned no usable app screenshots). Research is from public store pages, vendor support pages and two comparison articles collected 2026-12-02; sources in /Users/jeremiahsummers/Code/design-refs/cycle/SOURCES.md.

Screenshot folder: /Users/jeremiahsummers/Code/design-refs/cycle/ (outside repo, never committed)

Phase list:
1. Design doc (this document)
2. Server visibility rule (female + age 11+)
3. UI visibility rule (hidden, not disabled)
4. Cycle sub-page (today view, calendar, quick log, predictions, insights, reminders, settings)
5. Health advice per phase + food suggestions (linked to Nutrition + Recipes)
6. Beloved Support view for the husband (wife opts in, off by default)
7. Tablet + desktop layouts
8. Dark mode polish + reminders
9. Tests + verify
