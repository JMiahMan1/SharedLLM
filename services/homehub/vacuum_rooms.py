"""Vacuum room maps: which Roborock segment each household area lives on,
plus BLE auto-calibration that learns the mapping while the vacuum cleans.

Per vacuum (``entity_id``) the persisted document looks like::

    {
        "area_map": {"kitchen": 3, "living_room": 2},
        "sources": {"kitchen": "manual"},
        "ble_tracker": "tag_id_or_tracker_id",
        "ble_auto_learn": True,
        "ble_votes": {"3": {"kitchen": 4}},
    }

``area_map`` maps an area id to a segment id; ``sources`` records where each
mapping came from ("manual" or "ble"); ``ble_votes`` counts, per segment, how
often a linked BLE tracker was seen in each area while the vacuum was cleaning.
"""
from __future__ import annotations

import re
from typing import Any

KV_VACUUM_ROOMS = "vacuum_room_maps"

_ROOM_PLACEHOLDER = re.compile(r"^room\s*\d+$")

#: Floor keywords -> normalized floor. Anything a person might say that clearly
#: means one of the three canonical floors.
#: Numeric HomeHub floor ids (live areas carry floor_id "1"/"2") resolve the same
#: way as words, so "1"/"first floor" -> downstairs and "2"/"second floor" -> upstairs.
_FLOOR_ALIASES: dict[str, set[str]] = {
    "downstairs": {
        "downstairs", "down stairs", "down-stairs",
        "1", "floor 1", "floor_1", "level 1", "level_1",
        "main", "main floor", "first", "first floor", "1st floor",
        "ground", "ground floor",
    },
    "upstairs": {
        "upstairs", "up stairs", "up-stairs",
        "2", "floor 2", "floor_2", "level 2", "level_2",
        "second", "second floor", "2nd floor",
        "upper", "upper level",
    },
    "basement": {
        "basement", "cellar",
        "0", "-1", "lower", "lower level",
    },
}


def normalize_floor(value: Any) -> str | None:
    """Normalize a free-form floor value to ``downstairs``/``upstairs``/``basement``
    or another lowercased, trimmed string. Empty or None -> None."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    low = text.lower()
    for floor, aliases in _FLOOR_ALIASES.items():
        if low in aliases:
            return floor
    return low


def _normalize(text: Any) -> str:
    """Lower-case, strip everything that is not a letter or digit."""
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def _is_placeholder(name: Any) -> bool:
    """True for generic ``"Room N"`` segment names the vacuum fills in itself."""
    return bool(_ROOM_PLACEHOLDER.match(str(name or "").strip()))


class VacuumRoomManager:
    """Persisted per-vacuum area-to-segment maps with BLE auto-calibration."""

    def __init__(self, hub: Any) -> None:
        self.hub = hub
        #: In-memory fallback used when hub.store is None (unit tests).
        self._memory: dict[str, dict[str, Any]] = {}
        self._unsub: Any = None

    # -- persistence ---------------------------------------------------------
    def _all(self) -> dict[str, dict[str, Any]]:
        if self.hub.store is not None:
            return self.hub.store.get_kv(KV_VACUUM_ROOMS, {}) or {}
        return self._memory

    def _save_all(self, data: dict[str, dict[str, Any]]) -> None:
        if self.hub.store is not None:
            self.hub.store.set_kv(KV_VACUUM_ROOMS, data)
        else:
            self._memory = data

    def _vacuum(self, entity_id: str) -> dict[str, Any]:
        data = self._all()
        vac = data.get(entity_id)
        if vac is None:
            vac = {
                "area_map": {},
                "sources": {},
                "ble_tracker": None,
                "ble_auto_learn": True,
                "ble_votes": {},
            }
            data[entity_id] = vac
            self._save_all(data)
        return vac

    def _persist(self, entity_id: str, vac: dict[str, Any]) -> None:
        data = self._all()
        data[entity_id] = vac
        self._save_all(data)

    # -- floor resolution -----------------------------------------------------
    def _floor_hint(self, text: str) -> str | None:
        """Unmistakable floor keyword (downstairs/upstairs/basement) in text."""
        low = text.lower()
        if "downstairs" in low:
            return "downstairs"
        if "upstairs" in low:
            return "upstairs"
        if "basement" in low:
            return "basement"
        return None

    def area_floor(self, area_id: str) -> str | None:
        """Floor of an area: (1) persisted ``_area_floors[area_id]``, (2) the
        HomeHub area's ``floor_id`` (resolved through ``hub.floors`` when it is
        set, so ``1``/``"First Floor"`` -> ``downstairs``), (3) an unmistakable
        floor word in the area's name/area_id, else None."""
        area_id = str(area_id)
        # (1) persisted per-area floor overrides
        all_data = self._all()
        area_floors = all_data.get("_area_floors") or {}
        if area_id in area_floors:
            f = normalize_floor(area_floors.get(area_id))
            if f:
                return f
        # (2) HomeHub area.floor_id; when hub.floors knows the floor, pass its
        #     name (falling back to the floor id) through normalize_floor so
        #     "1"/"First Floor"/"Downstairs" all resolve to "downstairs".
        areas = getattr(self.hub, "areas", None) or {}
        area = areas.get(area_id)
        if area is not None and getattr(area, "floor_id", None):
            floor_id = str(area.floor_id)
            floors = getattr(self.hub, "floors", None) or {}
            floor = floors.get(floor_id)
            text = str(floor.get("name") or floor_id) if isinstance(floor, dict) else floor_id
            f = normalize_floor(text)
            if f:
                return f
        # (3) unmistakable name hint
        name = getattr(area, "name", None) or area_id
        return self._floor_hint(str(name))

    def _vacuum_area_id(self, entity_id: str) -> str | None:
        """The HomeHub area a vacuum is assigned to (entity area_id, else device area_id)."""
        hub = self.hub
        ent = hub.entities.get(entity_id) if hasattr(hub, "entities") else None
        if ent is not None and getattr(ent, "area_id", None):
            return str(ent.area_id)
        dev = None
        if ent is not None and ent.device_id:
            dev = hub.devices.get(ent.device_id) if hasattr(hub, "devices") else None
        if dev is not None and getattr(dev, "area_id", None):
            return str(dev.area_id)
        return None

    def _vacuum_display_name(self, entity_id: str) -> str:
        """Best human name for a vacuum: device display name, else friendly_name."""
        hub = self.hub
        ent = hub.entities.get(entity_id) if hasattr(hub, "entities") else None
        dev = None
        if ent is not None and ent.device_id:
            dev = hub.devices.get(ent.device_id) if hasattr(hub, "devices") else None
        if dev is not None and dev.display_name:
            return dev.display_name
        state = hub.states.get(entity_id) if hasattr(hub, "states") else None
        if state is not None:
            return str((state.attributes or {}).get("friendly_name") or "")
        return entity_id

    def vacuum_floor(self, entity_id: str) -> str | None:
        """Floor of a vacuum: (1) persisted vacuum ``floor``, (2) its device's
        area -> ``area_floor``, (3) an unmistakable floor word in its display
        name, else None."""
        # (1) persisted per-vacuum floor
        vac = self._vacuum(entity_id)
        floor = vac.get("floor")
        if floor is not None:
            f = normalize_floor(floor)
            if f:
                return f
        # (2) vacuum device's area_id -> area_floor
        area_id = self._vacuum_area_id(entity_id)
        if area_id:
            f = self.area_floor(area_id)
            if f:
                return f
        # (3) unmistakable floor word in the vacuum's display name
        return self._floor_hint(self._vacuum_display_name(entity_id))

    def _floor_source(self, entity_id: str) -> str | None:
        """Where the vacuum's resolved floor came from: manual/area/name/None."""
        vac = self._vacuum(entity_id)
        if vac.get("floor") is not None:
            return "manual"
        area_id = self._vacuum_area_id(entity_id)
        if area_id and self.area_floor(area_id):
            return "area"
        if self._floor_hint(self._vacuum_display_name(entity_id)):
            return "name"
        return None

    # -- BLE auto-calibration -----------------------------------------------
    def attach(self) -> None:
        """Subscribe once to ``state_changed`` on ``hub.bus``."""
        if self._unsub is None:
            self._unsub = self.hub.bus.subscribe(self._on_state_changed, "state_changed")

    def _on_state_changed(self, event_type: str, data: dict[str, Any]) -> None:
        new_state = data.get("new_state")
        if new_state is None:
            return
        entity_id = getattr(new_state, "entity_id", None)
        if not isinstance(entity_id, str) or not entity_id.startswith("vacuum."):
            return
        self._maybe_learn(entity_id, new_state)

    def _maybe_learn(self, entity_id: str, state: Any) -> None:
        vac = self._vacuum(entity_id)
        if not vac.get("ble_auto_learn"):
            return
        tracker_id = vac.get("ble_tracker")
        if not tracker_id:
            return
        if str(getattr(state, "state", None)) != "cleaning":
            return
        current_room_id = state.attributes.get("current_room_id")
        if not isinstance(current_room_id, int):
            return
        bt = getattr(self.hub, "bluetooth", None)
        if bt is None:
            return
        tracker = bt.trackers.get(tracker_id) if hasattr(bt, "trackers") else None
        if tracker is None:
            return
        area_id = getattr(getattr(tracker, "state", None), "area_id", None)
        if not area_id:
            return
        self.record_ble_observation(entity_id, current_room_id, area_id)

    def record_ble_observation(self, entity_id: str, segment_id: int, area_id: str) -> None:
        """Record one BLE vote: ``segment_id`` is in ``area_id`` while cleaning.

        When a segment has at least 2 votes and a strict majority (>50%) for one
        area, and that area was not mapped manually, the mapping is persisted.

        Cross-floor bleed-through guard: if the vacuum is on a known floor and
        the area the tracker was heard in is on a different known floor, the
        sighting is ignored so an upstairs scanner hearing a downstairs vacuum
        through the ceiling can never corrupt the downstairs map.
        """
        vac_floor = self.vacuum_floor(entity_id)
        room_floor = self.area_floor(area_id)
        if vac_floor is not None and room_floor is not None and vac_floor != room_floor:
            return
        vac = self._vacuum(entity_id)
        votes = vac.setdefault("ble_votes", {})
        seg_votes = votes.setdefault(str(segment_id), {})
        seg_votes[area_id] = int(seg_votes.get(area_id, 0)) + 1
        total = sum(seg_votes.values())
        if total < 2:
            return
        winner, count = max(seg_votes.items(), key=lambda kv: kv[1])
        if count <= total / 2:
            return  # not a strict majority
        area_map = vac.setdefault("area_map", {})
        sources = vac.setdefault("sources", {})
        if sources.get(winner) == "manual":
            return
        area_map[winner] = int(segment_id)
        sources[winner] = "ble"
        self._persist(entity_id, vac)

    # -- resolution ----------------------------------------------------------
    def _match_area(self, want: str) -> str | None:
        """Match an area by id, name or alias (case-insensitive)."""
        hub = self.hub
        areas = getattr(hub, "areas", None) or {}
        if want in areas:
            return want
        low = want.lower()
        for area in areas.values():
            if getattr(area, "name", None) and area.name.lower() == low:
                return area.area_id
            for alias in getattr(area, "aliases", []) or []:
                if alias.lower() == low:
                    return area.area_id
        return None

    def _segments(self, entity_id: str) -> list[dict[str, Any]]:
        state = self.hub.states.get(entity_id)
        if state is None:
            return []
        segs = state.attributes.get("segments") or []
        return [s for s in segs if s.get("id") is not None]

    def area_for_segment(self, entity_id: str, segment_id: int) -> str | None:
        """Area id mapped to a segment id, without creating or persisting anything."""
        vac = self._all().get(entity_id)
        if not vac:
            return None
        for aid, sid in (vac.get("area_map") or {}).items():
            try:
                if int(sid) == int(segment_id):
                    return str(aid)
            except (TypeError, ValueError):
                continue
        return None

    def _occupied_area_ids(self) -> set[str]:
        """Currently occupied area ids from live BLE trackers and device trackers."""
        occupied: set[str] = set()
        bt = getattr(self.hub, "bluetooth", None)
        if bt is not None and hasattr(bt, "trackers"):
            for tracker in bt.trackers.values():
                st = getattr(tracker, "state", None)
                if st is not None:
                    aid = getattr(st, "area_id", None)
                    if aid:
                        occupied.add(str(aid))
        for state in self.hub.states.all():
            if not str(state.entity_id).startswith("device_tracker."):
                continue
            aid = state.attributes.get("area_id")
            if aid:
                occupied.add(str(aid))
        return occupied

    def resolve_segments(self, entity_id: str, *,
                         area_ids: list[str] | None = None,
                         rooms: list[str] | None = None,
                         segments: list[int] | None = None,
                         exclude_occupied: bool = False) -> dict[str, Any]:
        """Resolve area ids / room names / segment ids to vacuum segment ids.

        Cross-floor safety guard: every candidate area's floor is compared
        against the vacuum's floor. When both are known and differ, that area's
        segment is never included and the area is recorded in
        ``wrong_floor_rooms``.

        Returns ``{"segment_ids", "matched_rooms", "unmapped_rooms",
        "skipped_occupied", "wrong_floor_rooms"}``.
        """
        hub = self.hub
        segs = self._segments(entity_id)
        seg_by_id: dict[int, dict[str, Any]] = {}
        seg_by_name: dict[str, int] = {}
        for s in segs:
            sid = int(s["id"])
            seg_by_id[sid] = s
            name = s.get("name")
            if name is not None:
                seg_by_name.setdefault(_normalize(name), sid)

        vac = self._vacuum(entity_id)
        area_map = {str(k): int(v) for k, v in (vac.get("area_map") or {}).items() if v is not None}

        segment_ids: list[int] = []
        matched_rooms: list[str] = []
        unmapped_rooms: list[str] = []
        skipped_occupied: list[str] = []
        wrong_floor_rooms: list[dict[str, Any]] = []

        #: The vacuum's resolved floor; used to refuse cross-floor cleaning.
        vac_floor = self.vacuum_floor(entity_id)

        def add_segment(seg_id: int, label: str) -> None:
            sid = int(seg_id)
            if sid not in segment_ids:
                segment_ids.append(sid)
            if label not in matched_rooms:
                matched_rooms.append(label)

        def area_name(area_id: str) -> str:
            area = hub.areas.get(area_id) if hasattr(hub, "areas") else None
            if area is not None and getattr(area, "name", None):
                return area.name
            return area_id

        def resolve_area_to_segment(area_id: str) -> int | None:
            if area_id in area_map:
                return area_map[area_id]
            area = hub.areas.get(area_id) if hasattr(hub, "areas") else None
            if area is None:
                return None
            candidates: list[tuple[int, bool]] = []  # (seg_id, is_placeholder)
            for label in [getattr(area, "name", None), *list(getattr(area, "aliases", []) or [])]:
                if not label:
                    continue
                sid = seg_by_name.get(_normalize(label))
                if sid is not None and sid in seg_by_id:
                    candidates.append((sid, _is_placeholder(seg_by_id[sid].get("name"))))
            if not candidates:
                return None
            non_placeholders = [sid for sid, ph in candidates if not ph]
            chosen = non_placeholders[0] if non_placeholders else candidates[0][0]
            return chosen

        occupied = self._occupied_area_ids() if exclude_occupied else set()

        # Collect candidate area ids.
        candidate_areas: list[str] = []
        explicit_request = bool(area_ids or rooms or segments)

        for aid in (area_ids or []):
            aid = str(aid)
            if aid not in candidate_areas:
                candidate_areas.append(aid)

        for room in (rooms or []):
            room = str(room)
            area_id = self._match_area(room)
            if area_id is not None:
                if area_id not in candidate_areas:
                    candidate_areas.append(area_id)
                if room not in matched_rooms:
                    matched_rooms.append(room)
                continue
            # Match directly against a segment name.
            sid = seg_by_name.get(_normalize(room))
            if sid is not None and sid in seg_by_id:
                add_segment(sid, seg_by_id[sid].get("name", f"Room {sid}"))
                if room not in matched_rooms:
                    matched_rooms.append(room)
            else:
                unmapped_rooms.append(room)

        if exclude_occupied and not explicit_request:
            # No specific areas/rooms: start from all mapped areas on this vacuum.
            candidate_areas = [a for a in area_map if a not in candidate_areas]

        if exclude_occupied:
            kept: list[str] = []
            for aid in candidate_areas:
                if aid in occupied:
                    name = area_name(aid)
                    if name not in skipped_occupied:
                        skipped_occupied.append(name)
                else:
                    kept.append(aid)
            candidate_areas = kept

        # Cross-floor safety guard: never include an area on a different known
        # floor than the vacuum. Record each refused area in wrong_floor_rooms.
        floor_kept: list[str] = []
        for aid in candidate_areas:
            room_floor = self.area_floor(aid)
            if vac_floor is not None and room_floor is not None and vac_floor != room_floor:
                area = hub.areas.get(aid) if hasattr(hub, "areas") else None
                wrong_floor_rooms.append({
                    "area_id": aid,
                    "name": getattr(area, "name", aid) if area is not None else aid,
                    "room_floor": room_floor,
                    "vacuum_floor": vac_floor,
                })
            else:
                floor_kept.append(aid)
        candidate_areas = floor_kept

        for aid in candidate_areas:
            sid = resolve_area_to_segment(aid)
            if sid is None:
                label = area_name(aid)
                if label not in unmapped_rooms:
                    unmapped_rooms.append(label)
                continue
            add_segment(sid, area_name(aid))

        for seg_id in (segments or []):
            sid = int(seg_id)
            if sid in seg_by_id:
                add_segment(sid, seg_by_id[sid].get("name", f"Room {sid}"))

        return {
            "segment_ids": segment_ids,
            "matched_rooms": matched_rooms,
            "unmapped_rooms": unmapped_rooms,
            "skipped_occupied": skipped_occupied,
            "wrong_floor_rooms": wrong_floor_rooms,
        }

    # -- REST view helpers ----------------------------------------------------
    def _vacuum_view(self, entity_id: str) -> dict[str, Any] | None:
        hub = self.hub
        state = hub.states.get(entity_id)
        if state is None:
            return None
        attrs = state.attributes or {}
        segs = self._segments(entity_id)
        vac = self._vacuum(entity_id)
        area_map = vac.get("area_map") or {}
        sources = vac.get("sources") or {}
        # Reverse map: segment id -> area id.
        seg_to_area: dict[int, str] = {}
        for aid, sid in area_map.items():
            try:
                seg_to_area[int(sid)] = str(aid)
            except (TypeError, ValueError):
                continue

        view_segments: list[dict[str, Any]] = []
        for s in segs:
            sid = int(s["id"])
            area_id = seg_to_area.get(sid)
            area = hub.areas.get(area_id) if area_id and hasattr(hub, "areas") else None
            view_segments.append({
                "id": sid,
                "name": s.get("name"),
                "mapped_area_id": area_id,
                "mapped_area_name": getattr(area, "name", None) if area is not None else None,
                "source": sources.get(area_id) if area_id else None,
            })

        current_room_id = attrs.get("current_room_id")
        current_area_id = None
        current_area_name = None
        if isinstance(current_room_id, int):
            for aid, sid in area_map.items():
                try:
                    if int(sid) == current_room_id:
                        current_area_id = str(aid)
                        break
                except (TypeError, ValueError):
                    continue
        if current_area_id and hasattr(hub, "areas"):
            area = hub.areas.get(current_area_id)
            if area is not None and getattr(area, "name", None):
                current_area_name = area.name

        return {
            "entity_id": entity_id,
            "name": attrs.get("friendly_name") or entity_id,
            "state": state.state,
            "current_room_id": current_room_id,
            "current_room": attrs.get("current_room"),
            "current_area_id": current_area_id,
            "current_area_name": current_area_name,
            "segments": view_segments,
            "area_map": area_map,
            "ble_tracker": vac.get("ble_tracker"),
            "ble_auto_learn": vac.get("ble_auto_learn", True),
            "ble_votes": vac.get("ble_votes", {}),
            "floor": self.vacuum_floor(entity_id),
            "floor_source": self._floor_source(entity_id),
        }

    def list_vacuums(self) -> dict[str, Any]:
        hub = self.hub
        vacuums: list[dict[str, Any]] = []
        for state in hub.states.all():
            if str(state.entity_id).startswith("vacuum."):
                view = self._vacuum_view(state.entity_id)
                if view is not None:
                    vacuums.append(view)
        areas = []
        for area in (getattr(hub, "areas", None) or {}).values():
            areas.append({
                "area_id": area.area_id,
                "name": area.name,
                "aliases": list(getattr(area, "aliases", []) or []),
                "floor": self.area_floor(area.area_id),
            })
        return {"vacuums": vacuums, "areas": areas}

    def get_vacuum(self, entity_id: str) -> dict[str, Any] | None:
        return self._vacuum_view(entity_id)

    def update_vacuum(self, entity_id: str, *,
                      area_map: dict[str, Any] | None = None,
                      ble_tracker: Any = None,
                      ble_auto_learn: Any = None,
                      floor: str | None = None,
                      area_floors: dict[str, str | None] | None = None) -> dict[str, Any] | None:
        hub = self.hub
        if hub.states.get(entity_id) is None:
            return None
        vac = self._vacuum(entity_id)
        if area_map is not None:
            clean: dict[str, int] = {}
            for aid, sid in area_map.items():
                if sid is None or sid == "":
                    continue
                try:
                    clean[str(aid)] = int(sid)
                except (TypeError, ValueError):
                    continue
            am = vac.setdefault("area_map", {})
            am.update(clean)
            sources = vac.setdefault("sources", {})
            for aid in clean:
                sources[aid] = "manual"
        if ble_tracker is not None:
            vac["ble_tracker"] = ble_tracker
        if ble_auto_learn is not None:
            vac["ble_auto_learn"] = bool(ble_auto_learn)
        if floor is not None:
            vac["floor"] = normalize_floor(floor)
        if area_floors is not None:
            data = self._all()
            af = dict(data.get("_area_floors") or {})
            for aid, f in area_floors.items():
                nf = normalize_floor(f)
                if nf:
                    af[str(aid)] = nf
                elif str(aid) in af:
                    del af[str(aid)]
            data["_area_floors"] = af
            self._save_all(data)
        self._persist(entity_id, vac)
        return self._vacuum_view(entity_id)

    def set_area_floors(self, area_floors: dict[str, str | None]) -> dict[str, str | None]:
        """Persist top-level ``_area_floors`` overrides (vacuum-agnostic)."""
        data = self._all()
        af = dict(data.get("_area_floors") or {})
        for aid, f in area_floors.items():
            nf = normalize_floor(f)
            if nf:
                af[str(aid)] = nf
            elif str(aid) in af:
                del af[str(aid)]
        data["_area_floors"] = af
        self._save_all(data)
        return af
