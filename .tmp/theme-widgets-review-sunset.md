# Free-tier vision review — Sunset theme, desktop (31 routes)

Source: `services/ui/.tmp/theme-widgets/sunset-hermetic-desktop-*.png` (1440×900, full-page).
Reviewed with the actual `read` tool, every `sunset-hermetic-desktop-*.png`. No image was rejected by content safety.

Expected tokens (`jarvis-default.pack.json` → theme `sunset`): bg `#171210`, surface `#231B17`,
text `#FFF7ED`, textMuted `#D6BFB0`, border `#3D302A`, accent `#FF7A45` (coral), accentAlt `#FBBF24`
(amber), ring2 `#FBBF24`, ring3 `#FB7185`. "Warm dark + coral" — no obsidian cyan, no porcelain white
paper, no leftover purple/blue.

Severity: 1 = page broken/crashes · 2 = major theme or layout break · 3 = visible off-theme/UX defect
· 4 = minor polish · 5 = clean / nitpick only.

## Per-page table

| # | Page | Sev | Issue | Fix |
|---|------|-----|-------|-----|
| 1 | `/` (home) | 3 | Header search row overflows its card: placeholder clipped mid-word ("Search knowledge & fi…") and the mic + filter buttons are cut off at the content edge (full-page shot, so real overflow, not scroll clipping). | Constrain the toolbar: `min-width:0` + truncating search input, keep icon buttons inside the flex row. |
| 2 | `/` (home) | 4 | Long unbroken chore title ("Supercali…thatkeepsgoing") runs to the card edge without ellipsis. | `overflow-wrap:anywhere` + line-clamp/ellipsis on chore titles. |
| 3 | `/` (home) | 4 | "BLE" badge is green; warning banner amber — acceptable semantics, but amber triangle + green pill is the only color noise on an otherwise clean page. | Leave if BLE green is semantic; otherwise tint to amber family. |
| 4 | `/admin` | 4 | Destructive "Sign everyone out and reset keys" is pure bright red — clashes with the coral/amber sunset palette. | Use a coral-derived danger (`#FB7185`-family) or a dark tonal button. |
| 5 | `/identity` | **1** | Route renders the error boundary ("Something went wrong"). The error UI is also off-theme: bright **blue** "Try again" primary button, cool navy page background. | Fix the crash (page throws during render) and re-theme the error boundary to sunset tokens (coral primary, warm bg). |
| 6 | `/notes` | 2 | Every note card shows **"NaN KB"** for size (all three), and the "Groceries" card is missing its date line the other two show. | Fix byte-size formatting (parse int/round) and the date fallback. |
| 7 | `/notes` | 3 | Header search placeholder clipped at right edge ("Search notes (tag:…)…") — same toolbar overflow as home. | Same toolbar width fix as `/`. |
| 8 | `/recipes` | 3 | Search placeholder clipped at right edge ("…chili, cheese, Mom…"). Empty otherwise; empty state is good. | Same toolbar width fix. |
| 9 | `/family` (chat) | 3 | Conversation pane header is cool **navy**; top-tab chips and composer pills (@Jarvis, Verse, Trivia, Games, Create, Poll) use leftover **blue/purple/teal** icon colors. Chat is the "BELVED/chat" surface and reads as two themes at once. | Warm the pane header; drive chip icons from theme accents (coral/amber/rose). |
| 10 | `/calendar` | 2 | Event time labels ("2:30 PM", "4:50 PM", "3:50 PM") are **obsidian-style cyan** — the one spot where the old theme leaks through on a priority page. | Map event-source colors to sunset coral/amber/rose. |
| 11 | `/weather` | 4 | Hero house illustration is a strongly cool-blue night gradient against the warm dark canvas (content imagery, but visually loud). | Warm-tint or re-grade the hero art per theme. |
| 12 | `/media` | 5 | Clean. Track title wraps to two lines; coral progress bar, coral pause FAB, good empty state. | — |
| 13 | `/wander` | 4 | "Step tracking" warning icon is blue/teal while the sibling warning is amber; map imagery is out of scope. | Use one warning icon color (amber). |
| 14 | `/health` | 3 | All three rings and the "Ready" badge are green-teal — sunset ring tokens are coral/amber/rose, so the hero rings look imported from another theme. | Drive rings + readiness chip from `ring/ring2/ring3`. |
| 15 | `/garden` | 2 | Whole content canvas is a **cool blue-gray**, not the warm `#171210` surface used by every other page, and "+ Add Plant" is a **bright blue** primary button. One of the most visible theme breaks. | Use theme bg/surface tokens; primary = coral. |
| 16 | `/guardian` | 3 | Hero shield icon is a cool blue gradient tile; stray red dot sits on the empty-state card's top border. | Tint the hero icon tile warm; remove/relocate the stray dot. |
| 17 | `/devices` | 2 | "+ Add device" is a **bright blue** primary button; card icons are cool gray/blue. | Primary = coral accent. |
| 18 | `/bible` | 5 | Clean. Amber empty-state card matches the theme well. | — |
| 19 | `/remote` | 4 | Selected "Kitchen speaker" chip is outlined in teal; rest (coral OK button, coral volume) is correct. | Selection state → coral. |
| 20 | `/cameras` | 4 | Dark blue video placeholders (content) plus a blue header icon; tile-corner icons (trash/fullscreen) are very low contrast. | Theme the header icon; raise corner-icon contrast to `textMuted`. |
| 21 | `/rooms` | 3 | "Cool" mode chip is cyan (with cyan snowflake) on an otherwise perfect coral page; trash icons red. | Mode chips → theme accents; keep at most one cool hue for "cool" semantics. |
| 22 | `/energy` | 4 | "DRAWING NOW 2.40 kW" value is cyan; the rest (amber bars, amber labels) is correct. | Value text → `accentAlt`/`text`. |
| 23 | `/history` | 4 | Active "Charts" pill is teal-filled; every other page's active pill is coral. | Reuse the shared coral segmented control. |
| 24 | `/lists` | 3 | "+ Add" button is **green**; coral "Reminders 2" tab and coral due-dates are correct. | Add button → coral/amber. |
| 25 | `/climate` | 3 | "Cool" snowflake chip and the blue "AC power" legend dot are cyan; card otherwise warm and correct. | Legend/mode colors from theme. |
| 26 | `/automations` | 2 | "+ New" primary is **bright blue**; the secondary Import/Export/Repairs/Helpers are correctly coral. | Primary → coral. |
| 27 | `/schedules` | 2 | Week-grid program blocks are filled **teal** and "+ New program" is **bright blue**; large area of off-palette fill on screen. | Program blocks → coral/amber gradient; primary → coral. |
| 28 | `/settings` | 3 | Theme row reads **"Dark"** instead of the active theme name "Sunset" (row label is "Dark tap (to cycle)"). | Show the active theme pack name. |
| 29 | `/settings` | 4 | "NOTIFICATIONS" appears twice — section heading, then again as the card title. | Drop the duplicated card header. |
| 30 | `/knowledge` | **1** | Route renders the error boundary ("Something went wrong"), same off-theme blue-button error UI. | Fix crash + theme error boundary (same as `/identity`). |
| 31 | `/workspaces` | 4 | "Raven Autonomous Scan" icon is purple (the brief explicitly calls out leftover purple) and the globe icon is blue; long titles correctly ellipsize. | Recolor scan/globe icons from theme accents. |
| 32 | `/artifacts` | 5 | Clean. Good empty state; storage bar empty at 0 B. | — |
| 33 | `/docs` | 4 | Empty state is bare text "No documents match." next to a big blank panel — the only page without the illustrated empty-state pattern used elsewhere. | Reuse the shared empty-state component. |
| 34 | `/lab` | 3 | "START FROM" chips (Audit Codebase, Sync Workspaces, Convert Files, Check Dependencies) have **blue** text/icons; queued mission's long unbroken title overflows its card without ellipsis. | Chip icons → theme accents; clamp mission titles. |
| 35 | `/profile` | **1** | Route renders the error boundary ("Something went wrong"), off-theme blue-button error UI. | Fix crash + theme error boundary. |

## Top-10 fix list

1. **Fix the three crashed routes** — `/identity`, `/profile`, `/knowledge` all render "Something went wrong" instead of content (sev 1). Highest priority; the review capture itself proves the throw.
2. **Theme the error boundary** — bright blue "Try again" primary and cool navy background are off-palette; should be coral-on-warm (visible on 3 of 31 screenshots, so it ships).
3. **Kill the bright-blue primary buttons** — "+ New" (automations), "+ Add device" (devices), "+ Add Plant" (garden) are `#3b82f6`-class blue; primary must be coral `#FF7A45`. Same fix covers Lists' green "+ Add".
4. **Garden page canvas is the wrong theme** — content surface is cool blue-gray while every other page is warm `#171210`; plus the blue primary above.
5. **Calendar event times are obsidian cyan** — swap to sunset coral/amber on a priority page.
6. **Schedules week grid** — teal-filled program blocks and blue "+ New program"; recolor to the coral→amber progress gradient.
7. **Health rings + "Ready" badge** are green-teal; drive from `ring`/`ring2`/`ring3` (coral/amber/rose).
8. **Header toolbar overflow** — search placeholders clip mid-word and action buttons spill past the card edge on `/`, `/notes`, `/recipes` (and look close on `/media`, `/docs`); add `min-width:0`/truncation.
9. **Notes "NaN KB"** on every card + Groceries card missing its date line.
10. **Sweep the leftover cyan/blue/purple icon accents** — chat top tabs & composer chips, family pane header navy, climate "Cool", rooms "Cool", energy "DRAWING NOW", remote selected chip, history "Charts" pill, workspaces Raven (purple) + globe, guardian/camera blue hero icons, lab START-FROM chips; and show the real theme name ("Sunset", not "Dark") in Settings → Theme.

## Cross-cutting notes

- **What works**: sidebar/nav, cards, toggles, coral FABs (media, chores progress ring), tab pills, warning banners, empty states (recipes, bible, artifacts, media, garden), workspaces title ellipsis, weather 7-day gradient bars.
- **Pattern behind most color bugs**: feature pages (garden, devices, automations, lists, schedules, lab, family, weather hero, health rings) carry per-feature hardcoded accents (blue/green/cyan/purple) that predate the token system; the pack tokens are only honored by shell components (sidebar, top bar, cards). The theme pack says "editable via theme packages — not hardcoded in components" — these pages still hardcode.
- No content-safety rejections; all 31 routes reviewed.
