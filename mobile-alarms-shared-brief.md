# Mobile App Alarms + shared household/user alarms

## Objective

Give the Jarvis **Mobile App** a first-class **Alarms** experience and make shared alarms across multiple devices clear and reliable:

- Personal (user-scoped) alarms that only the owner sees/controls.
- Household-scoped alarms shared across household members and devices, ringing/notifying the appropriate mobile/phone and selected devices.
- A mobile-friendly Alarms page/navigation entry with create/edit/list/stop/snooze/delete and multi-device targeting, reusing existing timer APIs and ringing primitives.

Baseline: SharedLLM `microservices` at `f91ac2608`, in the assigned worktree. Read code/tests first; keep changes scoped; do not push.

## Existing implementation to reuse

- API types: `services/ui/src/types/api.ts` (`TimerRecord`, `TimerTargetDevice`, `TimerDevicesResponse`; scope `user`/`household`/`family`; target_device/target_devices; recurrence, sound, emoji, etc.).
- Existing partial UI:
  - `services/ui/src/components/widgets/AmbientTimerWidget.tsx` — dashboard timer/alarm widget with type Alarm/Timer/Reminder, user/household scope, multi-device target selection, createTimer payload, pause/reset/delete, sounding/ringing via chime/native; tests `AmbientTimerWidget.test.tsx`.
  - `services/ui/src/components/family/AnnouncementsPanel.tsx` — family panel Alarm/Timer/Reminder with scope toggle, multi-device targets, sound/emoji/ESPHome script; tests `AnnouncementsPanel.test.tsx`.
  - `services/ui/src/pages/DisplayKiosk.tsx` — kiosk alarm ringing overlay/stop/snooze + `KioskHardware.startAlarmRing`/`stopAlarmRing`.
  - `services/ui/src/lib/chime.ts`, `services/ui/src/plugins/chatNotify.ts` (`ringAlarm`/`stopAlarm`), `services/ui/src/components/layout/navItems.ts`, `services/ui/src/App.tsx` routes. There is currently no dedicated Alarms page or `/alarms` route.
- Backend (already supports much of the data model):
  - Gateway `/api/communication/timers` GET/POST/DELETE and `/api/communication/timers/devices` (proxies execution `/execute/timers`, `/execute/timer`, `/execute/timers/devices`).
  - `services/execution/handlers/timer.py`: `HOUSEHOLD_BUCKET` (`__household__`), household timers (admin-only creation), scope/target_devices, Redis storage, list visibility (household timers visible to all; personal only owner), delete restrictions, `notify_timer_done` for household/all members, `ring_phone` for alarms/phone/mobile/apk targets.
  - `services/execution/main.py` `/execute/timers/devices` returns timer device options including Mobile App / Phone (ntfy), ESPHome nodes, TVs, HA speakers, sounds/emojis; target normalization `phone/mobile/apk/ntfy`.
  - `services/gateway/notices.py` phone alarm stream with Stop action; push callbacks; `docs/PUSH.md`, `docs/FAMILY_HUB.md`, `docs/FAMILY_MEMBER_PAGE.md`.
  - Existing tests cover admin household multi-device alarm, visibility for household members, deletion restrictions, phone-only alarm routing behavior.

## Requirements

### 1. First-class Mobile App Alarms page/navigation

- Add a dedicated Alarms route/page (e.g. `/alarms`) and make it easy to reach on mobile (responsive page; add appropriate navigation entry/icon while preserving existing nav/routes; existing `/family` and dashboard widget should remain).
- Show alarms/timers clearly, separating or filtering **Personal** vs **Household** alarms (and including relevant active/paused state, next trigger in local time, recurrence, target devices, sound/emoji, creator for household alarms). Avoid showing other users' personal alarms.
- Support create/edit/cancel/delete/pause/resume/reset/stop/snooze/+1 minute using existing APIs where supported; at minimum create/list/edit/delete/pause/resume/stop/snooze as backend supports. Reuse/extract shared form/list hooks/components from AmbientTimerWidget/AnnouncementsPanel where practical rather than duplicating inconsistent logic; preserve existing widget/panel tests.
- Creation form:
  - Alarm type with time (local timezone display), title, recurrence, sound/emoji.
  - Scope toggle **Personal** vs **Household** (household only allowed for admins per backend; show clear message/disable when not permitted; explain that household alarms are shared).
  - Multi-device target selection from `/api/communication/timers/devices` (e.g., Mobile App/Phone plus speakers/ESPHome/TV); allow selecting multiple targets; ensure payload sends `scope`, `target_device`, `target_devices` correctly and handles existing semantics.
  - Show which devices are selected and whether phone/mobile is targeted; if backend currently exposes only the virtual Mobile App/Phone (ntfy) target, display it clearly and ensure shared household alarms notify/ring each member's phone via existing household notification/ring_phone behavior; improve/extend backend if a concrete multi-mobile-device target list is needed and available from existing device data (do not invent unsupported devices).
- Mobile ringing/notification UX:
  - Ensure alarms targeting the mobile app/phone (or household notices routed to phone) ring/vibrate via existing `chatNotify.ringAlarm`/chime/native path, including stop/snooze/+1 actions; avoid double-ringing when dashboard widget/other pages are mounted or when multiple components react to the same event (centralize/dedupe ring state or stop events; ensure stopping on one surface stops others/peer surfaces where supported).
  - Make the ringing state obvious and accessible on mobile; respect existing permission/push behavior; don't break kiosk ring flow.
  - Background/local scheduling on Android is covered by a separate local-device job; focus this job on the UI/API/mobile app experience and ringing integration, and leave clear hooks/notes for the local scheduler job.

### 2. Shared household/user alarm correctness and tests

- Verify and fix any gaps in making multiple devices share alarms:
  - Household-scoped alarm visible to all household members and able to target multiple devices simultaneously; personal user alarm visible only to its owner; household creation/deletion permissions respected.
  - Household alarm rings/notifies each selected device and/or member phones as intended; stop/snooze actions work for shared alarms without letting a non-owner delete another user's personal alarm.
  - Mobile app shows truthful target devices and household ownership (created_by/creator name where available) and handles concurrent updates/refresh (poll/refetch or existing event sync).
- Add UI tests (Vitest) covering:
  - dedicated Alarms page/navigation present and mobile-friendly;
  - personal vs household tabs/filters and household alarm visibility/creator;
  - create household alarm with multiple target devices (assert payload includes scope/targets);
  - non-admin household scope behavior/messaging;
  - stop/snooze/delete actions and ringing/dedupe behavior;
  - existing AmbientTimerWidget/AnnouncementsPanel/DisplayKiosk tests still pass.
- Add/adjust backend tests (pytest) if API/behavior changes; keep existing household timer tests passing.
- Update relevant docs (`docs/FAMILY_HUB.md`, `docs/FAMILY_MEMBER_PAGE.md`, `docs/PUSH.md` or a focused section) describing mobile Alarms and shared alarm semantics.

## 3. Parent-managed alarms and reminders on kids' devices (required)

Parents/guardians/admins must be able to create, edit, pause/resume, delete, stop, snooze, and view alarms and reminders on their children's devices from the Mobile App Alarms experience and family management surfaces — not only on their own phone or household-wide targets.

Backend:
- Extend timer device listing (`/api/communication/timers/devices` / `/execute/timers/devices`) to expose per-member mobile/Guardian/ESPHome devices to authorized parents/admins (respecting existing family/device permissions), while keeping the generic `phone` target for self. Use stable target IDs associated with the owner/person (e.g. member device ID or a member-specific phone target) and include member display/device info in the `TimerTargetDevice` response. Filter out devices the requester may not control.
- Extend timer/reminder payload and storage to identify the target person/device/owner (e.g. `target_user`/`target_member` and/or member-specific device ID) plus `created_by`; preserve existing `scope` (`user`/`household`/`family`) behavior. When a parent sets an alarm/reminder for a child, store the child as target/owner so it appears in the child's alarm list and rings/notifies on the child's device(s), while the parent can still see/manage it via `created_by`. Household scope remains admin-only and shared across all members.
- Authorization: only parent/guardian/admin roles may target another member's devices. Children must not be able to create, modify, delete, or route alarms for parents/siblings/other members. Parents can manage/edit/cancel alarms they created for kids; kids can view and stop/snooze alarms targeted to their own device; never let a child delete another member's alarm or escalate permissions. Reuse existing Identity/Gateway family/Guardian permission checks and add tests for allowed/denied cases (admin/parent vs child vs sibling vs spouse; household admin rule preserved).
- Delivery: phone alarm/reminder notices and ring banners for targeted child alarms must route to the child's device/topic (existing ntfy/push person/device topics or device-specific delivery), not only the creating parent's phone. Support stop/snooze/+1 from both child and parent; household notices remain all-member with existing dedupe; preserve `ring_phone`/silent reminder semantics. Keep timer fields/target IDs consistent with the local-device scheduling job's future payloads.
- List/query: child sees alarms/reminders targeted to them plus household; parent/admin can see/manage ones they created for kids; created/updated timestamps and creator/owner fields are truthful; existing APIs stay backward-compatible. Add backend tests for device-listing visibility, target validation, persistence/ownership, list visibility, trigger/notify routing, stop/snooze/delete permissions, and household regressions.

Mobile/UI:
- In the Mobile App Alarms page add a "For" person/device selector visible to parents/admins (listing eligible family members/children and their devices from the new/existing API; hidden/disabled for children according to permissions). Selecting a child/device sets the target in create/edit payload and shows clearly "For <member> · <device>" in list/detail, with grouping/filtering (Me / kids / Household). Parents can stop/snooze/edit/delete from their app; the child's app shows the alarm/reminder in their Alarms page and can stop/snooze; ringing/notifications target matching devices/recipients.
- Support reminders as well as alarms, alongside multi-device/shared targets.
- Tests: Vitest for parent targeting UI, payload fields, role/permission cases, child view/stop/snooze, list grouping/creator display, and unchanged household shared alarms; backend pytest tests as above. Update docs (`FAMILY_HUB.md`, `FAMILY_MEMBER_PAGE.md`, `PUSH.md`, `MDM.md`, API docs as appropriate) with examples.

## Constraints / verification

- Do not introduce real personal/household data in fixtures/tests; use existing fake names/IDs.
- Do not touch timer text-parsing logic (separate Curator job); do not break local-device/offline work in other worktrees; small additive API changes only if required.
- Run targeted Vitest tests (new + existing alarm/panel/kiosk tests), relevant Python tests if backend changes, `ruff check` on touched Python, `bash scripts/check_no_dashes.sh`; report exact commands/results, files changed, remaining limitations. Commit locally; do not push.

## Deliverable

Local commit(s) + Curator JSON report with checklist evidence, test counts, and remaining issues.
