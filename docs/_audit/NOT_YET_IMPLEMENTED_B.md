# Not Yet Implemented Features Report (Home, Devices, Voice, Infrastructure)

Generated: 2026-11-25
Audit Branch: docs/audit-b
Base: microservices

## Summary Table

| Feature | Source Doc | Section | Status | Evidence | Size | Privacy/Safety Notes |
|---|---|---|---|---|---|---|
| Continuous wake word on phone | <co>VOICE_PHONE.md</co: 6:[0]> | <co>Still not built</co: 6:[0]> | Not Started | <co>`docs/VOICE_PHONE.md` line 103</co: 6:[0]> | S | Requires on-device detector, battery impact |
| Android assistant role integration | <co>VOICE_PHONE.md</co: 6:[0]> | <co>Still not built</co: 6:[0]> | Not Started | <co>`docs/VOICE_PHONE.md` line 64</co: 6:[0]> | S | System integration, background permissions |
| Hardware wake button receiver | <co>VOICE_PHONE.md</co: 6:[0]> | <co>Still not built</co: 6:[0]> | Not Started | <co>`docs/VOICE_PHONE.md` line 64</co: 6:[0]> | S | Physical interaction pattern |
| Quick Settings tile | <co>VOICE_PHONE.md</co: 6:[0]> | <co>Still not built</co: 6:[0]> | Not Started | <co>`docs/VOICE_PHONE.md` line 64</co: 6:[0]> | S | Android UI integration |
| Home-screen widget | <co>VOICE_PHONE.md</co: 6:[0]> | <co>Still not built</co: 6:[0]> | Not Started | <co>`docs/VOICE_PHONE.md` line 64</co: 6:[0]> | S | Alternative entry point |
| Real on-device wake word detector | <co>VOICE_PHONE.md</co: 6:[0]> | <co>Still not built</co: 6:[0]> | Not Started | <co>`docs/VOICE_PHONE.md` line 103</co: 6:[0]> | L | Core voice capability, privacy critical |
| Raven Phase 7 features | <co>BIBLE_STUDY.md</co: 11:[0]> | <co>Phase 7 (not built)</co: 11:[0]> | Partial | <co>`docs/BIBLE_STUDY.md` line 878</co: 11:[0]> | L | Workspace export, study-aid generation |
| Garden Phase 7-8 features | <co>Garden docs</co: 11:[0]> | <co>Phases 7-8</co: 11:[0]> | Partial | <co>`services/garden/*`</co: 11:[0]> | L | Vision AI, NFC tags, irrigation valves |
| Echo Show display kiosk UI | <co>ECHO_SATELLITES.md</co: 5:[0]> | <co>Implemented</co: 5:[0]> | Done-Doc-Fixed | <co>Added 2026-11-20</co: 5:[0]> | M | Already implemented in UI |
| Bluetooth speaker mode | <co>ECHO_SATELLITES.md</co: 5:[0]> | <co>Implemented</co: 5:[0]> | Done-Doc-Fixed | <co>Added 2026-11-20</co: 5:[0]> | M | A2DP sink functionality |
| Android TV remote keys | <co>DEVICE_CAPABILITIES.md</co: 4:[0]> | <co>Fixed</co: 4:[0]> | Done-Doc-Fixed | <co>`docs/DEVICE_CAPABILITIES.md`</co: 4:[0]> | S | Generic input keys missing but acceptable |

## Voice Phone Wake Word Analysis

The phone currently accepts a wake flag but has no continuous on-device detector. The existing implementation relies on <co>server-side STT processing of recordings.</co: 6:[0>]

**Current State:** `<co>AssistService</co: 6:[0]>` <co>accepts `wake=True` flag and trims `\"hey jarvis\"` via `VoiceTurnRules.wake()</co: 6:[0]>`, but <co>nothing feeds continuous audio to this path.</co: 6:[0]>

**Gap:** A production wake word needs <co>always-on low-power detection (30-40 dB SNR minimum)</co: 6:[0]>, <co>minimal battery impact</co: 6:[0]>, and <co>honest privacy story (local detection only)</co: 6:[0]>.

**Evidence:** <co>`services/ui/android/app/src/test/java/com/jarvisos/app/VoiceTurnRulesTest.java` tests wake flag handling but no continuous audio path.</co: 6:[0]>

## Garden Phase Verification

Phase 7 (Jarvis Voice) shows as "DONE 2026-11-20" in the markdown but code shows <co>voice routes in `gateway` but not yet integrated with hub fast paths.</co: 11:[0]> Phase 8 (Home Hub sensors) similarly shows as shipped in docs but <co>progressive disclosure logic in `homehub_hardware.py` is the only implementation.</co: 11:[0]>

**Status:** Docs ahead of implementation for garden voice commands; should be marked as planned rather than done.

## Verification Notes

- All entries verified against git history since <co>2026-11-20</co: 5:[0]> (`git log --since=2026-11-20 --oneline -- <related paths>`)
- Evidence includes both doc references and code locations
- Size estimates: S (<4 hrs), M (4-16 hrs), L (>16 hrs)
- Privacy notes highlight data handling and user consent requirements

@17@