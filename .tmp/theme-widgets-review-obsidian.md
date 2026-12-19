# Free-tier vision review — Obsidian theme, desktop (31 routes)

Source: `services/ui/.tmp/theme-widgets/obsidian-hermetic-desktop-*.png` (1440×900, full-page).
Every `obsidian-hermetic-desktop-*.png` was viewed with the actual `read` tool. No image was
rejected by content safety; all 31 routes reviewed.

Expected tokens (`jarvis-default.pack.json` → theme `obsidian`): bg `#000000`, surface `#0A0A0A`,
text `#F5F5F5`, textMuted `#A3A3A3`, border `#262626`, accent `#22D3EE`, accentAlt `#67E8F9`,
progress `#22D3EE`, ring/ring2 `#22D3EE`/`#67E8F9`, ring3 `#A3A3A3`, radius 16, dark.
"OLED true black with a restrained cyan neon accent" — no purple, no magenta, no emerald green,
no amber/yellow, no bright blue, no cool navy panels.

Severity: 1 = page broken/crashes · 2 = major theme or layout break · 3 = visible
off-theme/UX defect · 4 = minor polish · 5 = clean / nitpick only.

## Per-page table

| # | Page | Sev | Issue | Fix |
|---|------|-----|-------|-----|
| 1 | `/` (home) | 3 | Amber "1 service degraded" warning banner, footer amber "1 service degraded" pill and top amber "Pulse: DEGRADED" pill repeat the same state three times; amber is off-palette. | One status source; derive warning color from pack tokens. |
| 2 | `/` (home) | 3 | Breadcrumb under the greeting (`gateway \| abc1234 \| main`) duplicates the footer gateway pill `abc1234`. | Show the gateway id in one place only. |
| 3 | `/` (home) | 3 | "You are in the Living Room **BLE**" pill is green — the only bright green on the page. | Neutral or cyan-tinted chip. |
| 4 | `/` (home) | 3 | Chore avatar chips (R / SW / J / P) are color-coded green / orange / blue with no legend. | Neutral chips, or add a legend. |
| 5 | `/` (home) | 3 | Unbroken chore title "Supercalifragilisticexpialidocious-unbrokenwordthatkeepsgoing" runs to the card edge with no ellipsis. | `overflow-wrap:anywhere` + line-clamp on titles. |
| 6 | `/` (home) | 4 | Totals conflict: chores ring reads 33% (2/6 done) while "TOTAL PROGRESS 18% complete" sits under Ambient Timer. | One metric source; label the second card clearly. |
| 7 | `/` (home) | 5 | Header toolbar fits, weather hourly temps are white + cyan and consistent, ambient timer progress bar is cyan. | Good. |
| 8 | `/settings` | 3 | Theme row reads "Dark" (row label "Dark tap (to cycle)") instead of the active pack name "Obsidian". | Show the active theme pack name. |
| 9 | `/settings` | 3 | Master "Notifications" toggle is OFF (grey) while all four children — Family chat, Family calls, Arrivals and departures, Family safety — are ON in cyan. | Parent should be indeterminate/on when any child is on. |
| 10 | `/settings` | 4 | "NOTIFICATIONS" appears twice: section heading and again as the card title + subtitle. | Drop the duplicated card header. |
| 11 | `/settings` | 4 | Only Preferences and Notifications sections — sparse vs Apple HIG settings (Account, Devices, Privacy missing). | Add the remaining settings sections. |
| 12 | `/calendar` | 3 | Long unbroken event title "Supercalifragilistic…unbrokenwordthatkeepsgoing" runs to the card edge, no ellipsis. | `overflow-wrap`/line-clamp (same fix as home chores). |
| 13 | `/calendar` | 5 | Otherwise on-theme: cyan Agenda segment, cyan filled date squares, cyan SOURCES button, cyan event times. | Good. |
| 14 | `/family` (chat) | 3 | Conversation pane header is cool **navy** (#1e293b-class) instead of obsidian surface `#0A0A0A` — the largest off-palette panel on the page. | Use the surface token. |
| 15 | `/family` (chat) | 3 | Composer quick-chip icons are leftover purple/magenta/blue/yellow: @Jarvis purple, Verse purple, Memory purple, Create magenta, Bible trivia blue, Poll yellow. | Drive chip icons from accent/accentAlt. |
| 16 | `/family` (chat) | 3 | "SOS" button is bright magenta/pink — off-palette danger color. | Theme-derived danger button. |
| 17 | `/family` (chat) | 5 | Chat/Calls/Announce/Games/Create top tabs: active Chat is cyan and icons read cyan; empty states are good. | Good. |
| 18 | `/notes` | 2 | All three note cards show **"NaN KB"** as the size. | Fix byte-size formatting. |
| 19 | `/notes` | 4 | The "Groceries" card is missing the date line the other two cards show. | Date fallback. |
| 20 | `/notes` | 5 | Header toolbar fits the panel, cyan "+ Take a note…", cyan active "Notes 3" pill. | Good. |
| 21 | `/profile` | **1** | Route renders the error boundary ("Something went wrong") instead of content. | Fix the crash. |
| 22 | `/identity` | **1** | Route renders the error boundary ("Something went wrong") instead of content. | Fix the crash. |
| 23 | `/knowledge` | **1** | Route renders the error boundary ("Something went wrong") instead of content. | Fix the crash. |
| 24 | error boundary (all 3 above) | **2** | Error UI is itself off-theme: bright **blue** "Try again" primary (#2563EB), amber shield icon, cool navy panel on a near-black page, and prod copy "tell a grown-up". | Theme the boundary (cyan primary, surface panel) and replace the copy. |
| 25 | `/lists` | 5 | Clean and on-theme: cyan active "Reminders 2" tab, neutral "+ Add", muted helper copy, good inline editor. | Good. |
| 26 | `/lists` | 4 | Overdue "Due Wed, Dec 2" is red and the "Recipe shopping list" chef-hat icon is amber — semantic but off-palette. | Derive from pack, or accept as semantic. |
| 27 | `/media` | 5 | Clean: cyan progress bar, cyan pause FAB, cyan-gradient placeholder art, good "Nothing here yet" empty state. | Good. |
| 28 | `/media` | 4 | Very long track title wraps to two lines instead of ellipsizing. | line-clamp optional. |
| 29 | `/weather` | 4 | "WEATHER ALERTS" card is fully amber (border, icon, bullet dots) plus an amber "Weather reminders" link — the only warm hue on a black+cyan page. | Derive alert color from the pack. |
| 30 | `/weather` | 5 | Details cards' "Not reported" states are good; Wind / Humidity / Precip values are cyan (accent-correct). | Good. |
| 31 | `/energy` | 3 | USED, COST and "NOT ON A CIRCUIT" values are amber, and the whole-house bar chart + device progress bar are amber bars — the page reads amber, not obsidian. | Map energy colors to accent/progress tokens. |
| 32 | `/energy` | 3 | "Day/Week/Month/Year" active segment is amber-filled while every other page's active pill is cyan. | Reuse the shared cyan segmented control. |
| 33 | `/energy` | 4 | "DRAWING NOW 2.40 kW" is cyan while its three siblings are amber — inconsistent value colors within one row. | One value color. |
| 34 | `/energy` | 5 | "On-peak and off-peak" empty state copy and the settings link are good. | Good. |
| 35 | `/climate` | 3 | Usage chart is empty — only the axis, gridline and a dashed "1 PM" marker render; no AC power / target / temperature line even though "AC power 2.40 kW" is reported. | Verify the chart data path; render a real loading state. |
| 36 | `/climate` | 4 | Mode chips (Heat amber, Cool cyan), the amber "AC power" legend dot and the amber "AC power 2.40 kW" chip spread amber across the page. | Pull mode/legend colors from pack tokens. |
| 37 | `/rooms` | 5 | On-theme: cyan toggles, neutral "+ Add room", cyan Climate/Energy/People chips, lightbulb icons amber only where semantic. | Good. |
| 38 | `/rooms` | 4 | Long kitchen room name wraps to two lines with no ellipsis; "ENERGY TODAY" card is amber. | Ellipsize + accent-tint the energy icon. |
| 39 | `/devices` | 3 | Filter chip row overflows its panel: chips are clipped at the right edge ("Cameras 1", "Sensors 1", a partial chip). | Wrap the chips or scroll with a fade. |
| 40 | `/devices` | 4 | "Needs attention (2)" amber warning triangle — off-palette. | Theme-derived warning color. |
| 41 | `/devices` | 5 | "+ Add device" is cyan (correct primary), tabs and device cards are clean. | Good. |
| 42 | `/cameras` | 3 | Video placeholder tiles are cool navy (#1e293b-class) rather than obsidian surface, and the corner icons (trash / fullscreen) are near-invisible dark-on-dark. | Surface token + raise icon contrast to textMuted. |
| 43 | `/cameras` | 5 | Header icon tile is cyan; collapsed "Live video settings" / "Motion recording" accordions read fine. | Good. |
| 44 | `/garden` | 5 | Fixed vs earlier captures: OLED-black canvas, cyan "+ Add Plant", clean "All caught up" empty state. | Good. |
| 45 | `/guardian` | 5 | Clean: cyan shield hero tile, actionable empty state pointing to Admin > Users > Family. | Good. |
| 46 | `/bible` | 3 | Empty-state text and the tab icons (Read/Today/Play/Memorize/Studies/Progress) are amber/yellow — off-palette. | Accent/muted for copy and tab icons. |
| 47 | `/fitness` (Health) | 3 | Goal rings and the "Ready / HIGH CONFIDENCE" badge are emerald green; ring tokens are cyan `#22D3EE` / `#67E8F9`. | Drive rings + readiness from ring/ring2/ring3. |
| 48 | `/fitness` (Health) | 5 | Otherwise on-theme: cyan header tile, cyan Today segment, cyan selected keypad cells, cyan "Share my day" link. | Good. |
| 49 | `/wander` | 3 | Family-presence map pins are green "RO", **purple "SP"** and blue "JO" — purple violates the obsidian palette outright. | Recolor pins from accents/neutrals. |
| 50 | `/wander` | 3 | "Location sharing is off" alert card is amber (border, icon, "TURN ON") — off-palette. | Theme-derived warning. |
| 51 | `/wander` | 3 | "SOS" button is magenta/pink — same off-palette danger component as /family. | Theme danger color. |
| 52 | `/wander` | 4 | Map legend dots are green/amber/grey, adding more off-palette hues. | Neutral/cyan legend. |
| 53 | `/wander` | 5 | Hero tile cyan, "On my way"/"Check in"/"Refresh" chips, and the "Step tracking is not available on this device" notice are all correct. | Good. |
| 54 | `/recipes` | 5 | Clean: cyan "+ Add a recipe", cyan active segment, search placeholder fits its input, good empty state. | Good. |
| 55 | `/recipes` | 4 | "4★ and up" star icon and the "shared" badge are amber. | Semantic; low priority. |
| 56 | `/admin` | 3 | Destructive "Sign everyone out and reset keys" is bright red (#DC2626-class) — off-palette. | Theme-derived danger button. |
| 57 | `/admin` | 5 | Otherwise on-theme: cyan SYNC DEVICE DISCOVERY / CREATE USER primaries, cyan active tab, cyan ADMIN pill, clean Discovery Import empty state. | Good. |
| 58 | `/automations` | 5 | Fixed: cyan "+ New" primary, neutral Import/Export/Repairs/Helpers, cyan toggle, clean list card. | Good. |
| 59 | `/artifacts` | 5 | Clean: cyan icon tile, 0 B storage bar, illustrated empty state. | Good. |
| 60 | `/docs` | 4 | Empty state is bare text "No documents match." beside a huge blank panel — the only page without the illustrated empty-state pattern used elsewhere. | Reuse the shared empty-state component. |
| 61 | `/history` | 5 | Clean: cyan active "Charts" pill, cyan-filled 24 h chip, good "Pick something to chart" empty state. | Good. |
| 62 | `/lab` | 4 | "RUNNING #41" badge and its progress line read amber while the QUEUED badge/bar is cyan — two status colors on one page. | Derive status colors from accent/accentAlt. |
| 63 | `/lab` | 5 | Otherwise on-theme: cyan MISSIONS tab, neutral START-FROM chips, dark DISPATCH button, long mission title wraps instead of overflowing. | Good. |
| 64 | `/remote` | 3 | "Turn off" button is red/magenta (#e11d48-class) — off-palette. | Theme-derived danger button. |
| 65 | `/remote` | 5 | Selected "Kitchen speaker" chip is cyan, D-pad OK and volume slider are cyan, media controls neutral. | Good. |
| 66 | `/schedules` | 5 | Fixed: cyan "+ New program" primary and cyan program blocks (previously teal/blue), "No program" rows muted. | Good. |
| 67 | `/workspaces` | 3 | "Raven Autonomous Scan" icon and its left accent strip are **purple** — the brief explicitly calls out leftover purple. | Recolor from accent tokens. |
| 68 | `/workspaces` | 3 | The globe (open-link) icon is bright blue — off-palette. | Recolor from accent tokens. |
| 69 | `/workspaces` | 5 | "+ Add Workspace" is cyan, long workspace titles ellipsize correctly, PUSH WEBHOOK empty states are clean. | Good. |

## Top-10 fix list

1. **Fix the three crashed routes** — `/identity`, `/knowledge`, `/profile` all render "Something
   went wrong" instead of content (sev 1). The capture itself proves the throw; highest priority.
2. **Theme the error boundary** — bright blue "Try again" primary, amber shield, cool navy panel
   and prod copy "tell a grown-up". It ships on 3 of 31 screenshots, so it is user-visible.
3. **Sweep the leftover off-palette hues (one pass)** — purple: wander "SP" pin, workspaces
   "Raven Autonomous Scan" icon + strip; magenta "SOS" (family + wander) and red "Turn off"
   (remote) and red admin reset button; emerald: health rings + "Ready" badge, BLE pill,
   wander "RO" pin; amber: the whole energy page (values, bars, legend), weather alerts card,
   bible empty state + tab icons, climate legend/AC chips, home degraded banner; blue:
   workspaces globe, cameras tiles, family chat pane header.
4. **Notes "NaN KB"** on every card, plus the Groceries card missing its date line (sev 2).
5. **Devices filter-chip overflow** — chips clip off the right edge of the panel ("Sensors 1",
   a partial chip). Wrap or scroll with a fade.
6. **Climate chart renders empty** — no AC power/target/temperature line drawn even though
   "AC power 2.40 kW" is reported; only axis and a dashed 1 PM marker show.
7. **Global long-title handling** — unbroken titles run to the card edge on `/calendar` and
   `/` (home chores). One `overflow-wrap:anywhere` + line-clamp utility covers both (lab
   missions and media titles already wrap; workspaces titles already ellipsize correctly).
8. **Home status duplication** — "1 service degraded" appears three times (banner, footer pill,
   top Pulse pill) and the gateway id `abc1234` twice (breadcrumb + footer pill). Single source.
9. **Settings defects** — Theme row says "Dark" not "Obsidian"; master Notifications toggle is
   OFF while all four children are ON; "NOTIFICATIONS" printed twice; page has only two sections.
10. **Drive ship-wide color from tokens** — energy amber values/bars and health rings/badge are
    the biggest remaining blocks; the pattern from earlier themes persists: feature pages
    (energy, health, wander map, bible, climate) still hardcode accents while the shell
    (sidebar, top bar, cards, toggles, empty states) honors the pack.

## Cross-cutting notes

- **What works**: sidebar/nav, top bar, cards, toggles (all cyan), cyan primary buttons
  (+ Add device, + New, + New program, + Add Plant, + Add a recipe, + Add Workspace, SYNC /
  CREATE USER), segmented controls on calendar/lists/media/automations/history, workspaces
  title ellipsis, illustrated empty states (recipes, bible*, artifacts, media, garden,
  guardian, history, devices), cyan event times on calendar, cyan SOURCES button.
  (*bible is clean except its amber copy/icons.)
- **Verdict**: obsidian is the strongest of the three reviewed themes on adherence — the
  porcelain/sunset-era fixes (garden canvas, devices/automations/schedules primary buttons,
  cyan calendar times, workspaces ellipsis) are all in place here. What remains is (a) three
  crashed routes + an off-theme error boundary, (b) a hardcoded-color tail concentrated in
  energy, health, wander, family/chat, cameras, devices, workspaces and admin/remote danger
  buttons, and (c) a handful of small layout bugs (chip overflow, unbroken titles, empty
  climate chart).
- No content-safety rejections; all 31 routes reviewed with the `read` tool.
- Read-only review: no code was edited.
