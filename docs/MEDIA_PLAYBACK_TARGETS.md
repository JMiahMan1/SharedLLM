# Media playback targets

Where media playback lands, and why. Every media playback path in the execution
service asks the one resolver -- `services/execution/playback_target.py` --
before dispatch, so an announcement-only endpoint never receives media and a
named device is never swapped for something else.

This document describes the contract generically: no household's entities,
rooms or integrations are named. Everything the resolver decides comes from
the hub's capability index (`services/execution/capability_index.py`:
abilities, `device_id`, area, availability, integration) and Home Assistant's
states. With no capability index (a plain Home Assistant) the resolver changes
nothing and every caller keeps its old behaviour.

---

## 1. The problem

A voice satellite typically exposes two `media_player` entities on one HA
device:

- an **announcement/TTS-only player**: it can `announce` (voice replies,
  streams) but has no `play_media`;
- the **real speaker**: a Music Assistant player, a Cast device, or an
  ESPHome speaker with `play_media`.

A request that names no device -- or names the satellite -- must land on the
playable one: never on the announcement endpoint, never on another room's
speaker or TV, never on a remote-only entity that cannot take media at all.

## 2. Precedence -- the whole feature, in order

1. **An explicit target wins.** A named entity or device is never replaced by
   the initiating satellite. A target that can only announce (or cannot take
   media at all, like a remote-only entity) is mapped to the playable entity
   on the same physical device. When no playable sibling may be used, the
   request fails clearly -- it never falls back to another device.
2. **A satellite's own request plays on its own speaker.** The satellite
   entity itself when it can play media, else the playable sibling on its
   device. Never another room.
3. **RBAC is never bypassed.** Only entities the caller may use are chosen. A
   sibling the caller may not use is a clear failure naming the problem, never
   a silent substitute.

## 3. Sibling mapping

When the target cannot play media, candidates are collected in this order and
the first usable one wins:

| # | Candidate | Why |
|---|---|---|
| 1 | The player whose queue drives the target (`active_queue` on its state names the target, and it has `play_media`) | Music Assistant's twin of an HA player: it is the player that actually serves the queue, even when its own device entry differs. |
| 2 | Playable entities on the same physical device (`device_id`) | The speaker beside the announcement endpoint on one satellite/TV device. |
| 3 | A same-named playable twin elsewhere (same friendly name) | The Music Assistant twin of an HA player whose names match. |

Filters applied to every candidate:

- **Capability**: must have `play_media`. Remote-only entities (no
  `play_media`, no `announce`) are never targets and never siblings.
- **Availability**: a state of `unavailable`/`unknown`, or an index entry
  marked unavailable, is not usable -- the failure says the speaker sharing
  the device is unavailable.
- **Hidden entities are never candidates**: only `media_targets()` (which
  drops hidden entities) and the states' own queues are consulted, so hidden
  protocol legs never surface.
- **RBAC**: each candidate is checked against the caller's entity permissions
  (`services/execution/entity_access.py`); denied ones are reported separately
  so the failure can name what is wrong.

**Scoring** among usable candidates is deterministic: for `purpose="video"` a
screen (`device_class: tv`, or `show_url`/`launch_app`) is preferred; then the
playing/paused state beats idle; then index availability; then the entity id.
The same input always yields the same target -- never a random pick.

## 4. Where the resolver is asked

| Path | What happens |
|---|---|
| `handle_media_play` (all play branches: search-everywhere/`media_finder`, video, podcast, audiobook, URL, music) | The resolved entity is mapped before volume, power-on and dispatch; every branch and the activity feed see the resolved target. |
| `handle_media_transport` (queue commands: play/resume/pause/stop/next/previous/seek/shuffle_set/repeat_set) | A queue command on an announcement-only endpoint acts on the playable sibling, so transport hits the player that is actually playing -- the same target playback resolved to, and the same target the ABS session was stored for. |
| `handle_audiobookshelf` (actions `play`, `play_by`, `play_podcast_episode`, `resume`) | The gateway reaches this handler directly; the target is mapped before dispatch so the ABS session is stored for -- and playback and resume act on -- the playable entity. |
| `MediaPlaybackService.play` (hardware branch) | The resolved target is what gets persisted to the playback registry, keeping "now playing" and transport-without-a-target in step with the real playback. |

`media_finder`'s candidates and `play_candidate` dispatch all use the entity
id they are given, so resolving before `find_and_play` is enough; the
Audiobookshelf handler's own mapping is idempotent and covers direct
gateway calls.

## 5. What deliberately does NOT change

- **Volume, mute and remote commands stay on the entity the caller named.** A
  satellite's own player sets the speaker output its voice replies and streams
  come from; moving volume to a sibling would silence the replies. (The
  existing mirror to the Music Assistant twin still applies where it did.)
- **Announcement/TTS reply routing.** Voice replies keep going to the
  satellite's own announcement endpoint via `voice_context["media_player"]`
  (HomeHub's `own_media_player()`). The resolver only answers "where does
  playback go"; it never touches the reply contract.
- **`voice_satellite_playback` semantics** (`this_device` / `last_used`,
  gateway): the gateway still picks the satellite's own player for
  `this_device` and the household's cached device for `last_used`. When that
  pick is announcement-only, the resolver maps it to the playable sibling --
  a remembered target still plays.
- **The no-borrowing rule for Music Assistant twins**
  (`resolve_mass_entity`): an MA player is never borrowed from another device
  in the same room; the resolver's sibling rules follow the same physical
  device identity.
- **Plain Home Assistant (no capability index).** The resolver returns the
  target unchanged ("no capability index to map by"), and a hub that does not
  answer keeps the named target with a warning -- guessing at siblings would
  be worse than keeping what was named.

## 6. Failures are clear, never silent

`TargetUnusable` (a `ValueError`, so existing callers keep working) carries a
spoken-ready message naming what is missing:

- the target can only announce / cannot play media, **and** the playable
  speaker sharing its device is not one the caller may use (RBAC denial);
- the target can only announce and the speaker sharing its device is
  unavailable;
- the target can only announce and has no playable speaker of its own -- the
  request asks the person to name a speaker that can play media.

None of these falls back to another room's device. Every decision is logged
with its reason (`[media/target]`, `[media/transport]`, `[abs/target]`), so a
voice answer can be traced to the capability that chose it.

## 7. Tests

`services/execution/tests/test_playback_target.py` covers the contract with
invented fixtures (a satellite device with an announcement endpoint + MA
speaker, a TV device with Cast/MA/remote-only legs, another room's speaker):
sibling mapping, explicit-target preservation, video screen preference, queue-
driven twins, hidden legs, RBAC denials, unavailable entities, no cross-room
borrowing, deterministic picks, transport and ABS integration, and the
satellite's-own-speaker rule.
