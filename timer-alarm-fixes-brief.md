# Fix next-occurrence timer/alarm parsing and verify audible-until-stopped alarms

## Context and bug

A Loft Jarvis voice alarm test exposed a date-boundary bug:

- At 22:06 local (05:06 UTC on the next day) the user said: "Set an alarm for 10, 10 p.m."
- Gateway/execution accepted `TimerRequest {action: "add", time_str: "10:10 PM", title: "Alarm"}` and returned: "Set timer 'Alarm' for 10:10 PM."
- But Redis stored `expires_at: 2026-12-20T05:10:00+00:00` (10:10 PM local *the following night*) instead of 10:10 PM a few minutes later.
- The alarm never fired at 10:10 PM; it is still pending a day late.

Current code in `services/execution/handlers/timer.py` (add action):

```python
now = datetime.now(UTC)
...
dt = dateparser.parse(time_str, settings={"PREFER_DATES_FROM": "future"})
if dt:
    if dt.tzinfo is None:
        dt = dt.astimezone()
    expires_at = dt.astimezone(UTC)
    if expires_at <= now:
        expires_at += timedelta(days=1)
```

`dateparser` is anchoring the date from UTC/container date (already the next day at 05:06 UTC), then the naive/aware conversion interprets the wall time in the container timezone, yielding the wrong day. The handler must use the user's local timezone and compute the **next upcoming occurrence** of the requested wall-clock time.

## User requirements

Exact intent from the user:
- "by default an alarm should set for the next hour that is said, not the next day."
- "for example I said set an alarm for 10:10. the Next 10:10 was 10:10 PM tonight. So it should have set gone off at 10:10PM tonight. That should be the default."
- "Now if I said 10:10 at 9:30 AM this morning it should of set the alarm for 10:10 AM."
- "However if I was to say 10:10 this evening, or 10:10 PM then it would set it for the evening."
- "If I would have said set the alarm at 10:10 Tomorrow night then 10:10 PM tomorrow would be correct as it stands now it is not, the Alarm should have went off (gave an audible noice until toold to stop) at 10:10 this evening and it did not."

So implement both:
1. Correct local timezone + next-occurrence parsing for timer/alarm requests.
2. Verify/fix that alarms ring audibly until explicitly stopped (Stop/Snooze/+1 minute), including the voice-satellite and Android kiosk paths where applicable.

## Required behavior

### A. Time parsing (next occurrence semantics)

- Resolve the user's timezone from the request/user settings (Identity/GlobalSetting/user context). Inspect how gateway/orchestrator builds `user_context` and how `TimerRequest` reaches execution; propagate timezone if missing rather than hardcoding a zone. If no timezone is available, fall back to configured/server local timezone, and keep this documented.
- Evaluate all times in the user's local wall clock (`zoneinfo`), then convert the chosen instant to UTC for storage/Redis; DST transitions must remain correct.
- Bare times like `"10:10"` (no AM/PM/period word): consider the upcoming AM and PM occurrences of that clock time in the user's timezone (today, then following day as needed) and pick the **earliest strictly-future occurrence**. Examples:
  - now 22:06 local, `"10:10"` -> 22:10 local same night (4 minutes later).
  - now 09:30 local, `"10:10"` -> 10:10 local same morning.
  - now 23:30 local, `"10:10"` -> next 10:10AM if that is the next occurrence (11h40m), not automatically the next-day PM or +24h; document the chosen rule and test it.
- Explicit period/qualifier:
  - `"10:10 PM"`, `"10:10 p.m."`, `"10:10 this evening"`, `"10:10 tonight"` -> PM/evening occurrence, today if still future, otherwise next day.
  - `"10:10 AM"`, `"10:10 in the morning"`, `"10:10 this morning"` -> AM occurrence, today if future, otherwise next day.
  - `"10:10 tomorrow night"` / `"10:10 tomorrow evening"` -> tomorrow's evening (PM) occurrence, not same day; `"tomorrow"` without period should respect earliest appropriate occurrence on tomorrow's date (document).
  - `"10:10 tonight"` and `"10:10 this evening"` must not mean today's morning/noon.
- Keep duration timers (`duration_str`, e.g. 10 minutes) unaffected.
- Keep explicit dates/days if already supported; if the current parser supports full dates, avoid regressing them.
- Avoid changing type=`timer` semantics except alarm/title behavior already present; verify message uses local time (`Set ... for 10:10 PM.`).
- Add unit tests in `services/execution/tests/test_timer.py` (and gateway/orchestrator tests if timezone propagation is added) covering:
  - 22:06 local / 05:06Z next-day UTC regression (`10:10 PM` -> 22:10 local same date, not +1 day).
  - 09:30 local `10:10` -> 10:10 AM same day.
  - 22:06 local `10:10` -> 22:10 PM same day.
  - 11:00 local bare `10:10` -> next upcoming 10:10 PM (nearest future).
  - 23:30 local bare `10:10` -> next 10:10 AM next day (nearest future).
  - `10:10 this evening`, `10:10 tonight`, `10:10 tomorrow night`, `10:10 in the morning`, `10:10 PM/AM`.
  - timezone crossing UTC date boundary (e.g. America/Los_Angeles) and DST boundary if feasible.
  - duration timer regression; timer set on a specific local timezone context persists correct UTC and response local time.

### B. Audible alarm until stopped

- Trace and verify the complete alarm path from `/execute/timer` add -> Redis `timer:*` -> automation scheduler -> execution `/execute/trigger` -> `notify_timer_done` + `satellite_timers.send(..., "finished", ...)` -> HomeHub `assist_satellite.timer_event` -> ESPHome/HA satellite ring; and the Kiosk/Android local ringer path (`KioskHardwarePlugin.startAlarmRing` / `KioskAlarmPlayer` / `DisplayKiosk.tsx`).
- Confirm the alarm sound loops/continues until **Stop** (and supports Snooze/+1 minute/Stop callback) rather than stopping after a single chime. If the satellite/ESPHome/voice-assistant event or Android kiosk ring implementation stops early or only plays once, fix it in the appropriate service/client code/tests (do not break timer/notification fallback behavior).
- Verify stop/snooze/+1 minute handling clears ringing state on satellite and Android kiosk; add tests for the state transitions/contracts (mock HA service calls; Android/JVM tests where applicable; run existing timer tests).
- If a complete live device fix cannot be made from this repo alone, document the exact external limitation in the report and still add tests/guards for the local behavior that is in this repo.

## Verification

- Run relevant suites (`services/execution/tests/test_timer.py`, gateway timer/push tests, any Android unit tests available, plus broad targeted tests) and lint/type checks if configured.
- Preserve existing timer/alarm/announcement fallback behavior and tests.
- Commit locally in the worktree (do not push) and write the Curator JSON report with changed files, test results, and any remaining external limitations.
