"""Screen-time metrics: one small row per child per day, and what parents can
learn from a fortnight or a month of them.

The rollup exists so a parent's page does not have to walk every lock event,
request and usage reading each time it loads, and so the numbers survive the
telemetry service's retention. It is computed from what already exists:

* ``ScreenRules`` for the limit in force,
* telemetry's daily usage (minutes, app minutes, first and last use),
* ``ScreenTimeRequest`` and ``GuardUnlockRequest`` for asks and answers,
* ``DeviceEvent`` rows for locks, app blocks, parent unlocks and the status
  reads that prove a device was still checking in.

Only aggregate numbers are kept: no message, site or app content.
"""
from __future__ import annotations

import json
import logging
import statistics
from collections import Counter
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any

from sqlalchemy import delete
from sqlmodel import Session, select

from services.common.screen_time import limit_for, parse_hhmm
from services.identity.models import (
    Device,
    DeviceEvent,
    GuardUnlockRequest,
    ScreenRules,
    ScreenTimeMetric,
    ScreenTimeRequest,
    User,
)

log = logging.getLogger("screen-metrics")

#: How long one metric row is kept. A year is enough to compare seasons; the
#: account export keeps the same rows for the person.
METRICS_RETENTION_DAYS = 366
#: A limit suggestion is rounded to this many minutes (a quarter of an hour).
SUGGEST_ROUND_MIN = 15
#: Status reads are recorded once per device per local day.
SEEN_EVENT = "device_seen"


def _at(value: Any, tz: tzinfo) -> datetime | None:
    """An ISO time from the database or a phone, in the household's zone."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.astimezone(tz)


def _iso(value: datetime) -> str:
    return value.isoformat()


def _day_start(day: date, tz: tzinfo) -> datetime:
    return datetime.combine(day, time.min, tz)


def _day_end(day: date, tz: tzinfo) -> datetime:
    return _day_start(day + timedelta(days=1), tz)


def _usage_inputs(usage: dict[str, Any] | None) -> dict[str, Any]:
    """The parts of one telemetry day this module reads, defended against
    older records that stored numbers as strings."""
    usage = usage or {}
    try:
        millis = max(0, int(usage.get("millis") or 0))
    except (TypeError, ValueError):
        millis = 0
    apps = []
    for app in usage.get("apps") or []:
        if not isinstance(app, dict) or not app.get("package"):
            continue
        try:
            app_ms = max(0, int(app.get("millis") or 0))
        except (TypeError, ValueError):
            app_ms = 0
        apps.append({"package": str(app["package"]), "millis": app_ms})
    apps.sort(key=lambda a: (-a["millis"], a["package"]))
    return {
        "reported": bool(usage),
        "millis": millis,
        "apps": apps,
        "first_use": usage.get("first_use"),
        "last_use": usage.get("last_use"),
        "sessions": usage.get("sessions") or 0,
    }


def _epoch(value: Any, tz: tzinfo) -> datetime | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    return datetime.fromtimestamp(number / 1000, tz)


def _overlap_minutes(start: datetime | None, end: datetime | None,
                     day_start: datetime, day_end: datetime) -> int:
    if start is None:
        return 0
    finish = end or day_end
    left = max(start, day_start)
    right = min(finish, day_end)
    if right <= left:
        return 0
    return round((right - left).total_seconds() / 60)


def _event_extra(row: DeviceEvent) -> dict[str, Any]:
    try:
        value = json.loads(row.extra or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _paired_locks(rows: list[dict[str, Any]], tz: tzinfo) -> list[dict[str, Any]]:
    """Lock sessions from lock_started/lock_ended rows, paired by lock id."""
    out: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for row in rows:
        event, extra = row["event"], row.get("extra") or {}
        if event == "lock_started":
            lock_id = str(extra.get("lock_id") or f"{row['device_key']}:{row['at']}")
            entry = {
                "id": lock_id, "start": _at(row["at"], tz), "end": None,
                "reason": str(extra.get("reason") or "unknown"),
            }
            out.append(entry)
            by_id[lock_id] = entry
        elif event == "lock_ended":
            entry = by_id.get(str(extra.get("lock_id") or ""))
            if entry is None:
                entry = {"id": str(extra.get("lock_id") or row["at"]), "start": None,
                         "end": None, "reason": str(extra.get("reason") or "unknown")}
                out.append(entry)
            entry["end"] = _at(row["at"], tz)
    return out


def _paired_app_blocks(rows: list[dict[str, Any]], tz: tzinfo) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for row in rows:
        event, extra = row["event"], row.get("extra") or {}
        if event == "app_blocked":
            block_id = str(extra.get("block_id") or f"{row['device_key']}:{extra.get('package', '')}:{row['at']}")
            entry = {
                "id": block_id, "package": str(extra.get("package") or "unknown"),
                "why": str(extra.get("why") or "blocked"), "start": _at(row["at"], tz), "end": None,
            }
            out.append(entry)
            by_id[block_id] = entry
        elif event == "app_unblocked":
            entry = by_id.get(str(extra.get("block_id") or ""))
            if entry is not None:
                entry["end"] = _at(row["at"], tz)
    return out


def _grant_usage_minutes(grant: dict[str, Any], usage: dict[str, Any], tz: tzinfo) -> int:
    """Minutes of the granted window the child appears to have used.

    Telemetry has the day's first and last use, not a continuous trace, so
    this is a measured overlap, capped at what the parent gave: it never
    claims more extra time than was granted.
    """
    granted = int(grant.get("minutes") or 0)
    if granted <= 0:
        return 0
    start = _at(grant.get("at"), tz)
    end = _at(grant.get("until"), tz) or (start + timedelta(minutes=granted) if start else None)
    if start is None or end is None:
        return 0
    kind = str(grant.get("kind") or "")
    app = str(grant.get("app") or "")
    if app and kind in ("app_unblock", "allow_for_a_while"):
        app_ms = next((a["millis"] for a in usage.get("apps", []) if a["package"] == app), 0)
        return min(granted, round(app_ms / 60000))
    first = _epoch(usage.get("first_use"), tz)
    last = _epoch(usage.get("last_use"), tz)
    if first is None or last is None:
        return 0
    return min(granted, _overlap_minutes(max(first, start), min(last, end), start, end))


def _near_bedtime(stamp: datetime | None, bedtime: time | None) -> bool:
    """Within the half hour before bedtime (and at bedtime itself)."""
    if stamp is None or bedtime is None:
        return False
    minutes = (bedtime.hour * 60 + bedtime.minute) - (stamp.hour * 60 + stamp.minute)
    return 0 <= minutes <= 30


def _request_rows(requests: list[ScreenTimeRequest], unlock_requests: list[GuardUnlockRequest],
                  tz: tzinfo) -> list[dict[str, Any]]:
    """Both kinds of ask, normalised, with the day they belong to."""
    out: list[dict[str, Any]] = []
    for r in requests:
        created = _at(r.created_at, tz)
        decided = _at(r.decided_at, tz)
        out.append({
            "kind": "screen_time", "day": r.day, "status": r.status,
            "requested": r.minutes, "granted": r.granted_minutes,
            "parent": r.decided_by or "", "created": created, "decided": decided,
        })
    for r in unlock_requests:
        created = _at(r.created_at, tz)
        decided = _at(r.decided_at, tz)
        out.append({
            "kind": "unlock", "day": created.date().isoformat() if created else "",
            "status": r.status, "requested": r.minutes_asked, "granted": r.minutes_granted or 0,
            "parent": r.decided_by or "", "created": created, "decided": decided,
        })
    return out


def build_day(
    day: date,
    *,
    tz: tzinfo,
    rules: dict[str, Any],
    usage: dict[str, Any] | None,
    requests: list[dict[str, Any]],
    lock_rows: list[dict[str, Any]],
    unlocks: list[dict[str, Any]],
    seen: bool,
    now: datetime,
) -> dict[str, Any]:
    """Everything one child did with their screen time on one local day."""
    usage_in = _usage_inputs(usage)
    start, end = _day_start(day, tz), _day_end(day, tz)
    limit = limit_for(rules, day)
    used_min = round(usage_in["millis"] / 60000)
    day_locks = [s for s in _paired_locks(lock_rows, tz)
                 if (s.get("start") or s.get("end")) and (s.get("start") or s.get("end")).date() == day]
    locked_minutes = sum(_overlap_minutes(s.get("start"), s.get("end"), start, min(end, now)) for s in day_locks)
    reason_minutes: Counter[str] = Counter()
    for session_row in day_locks:
        reason_minutes[session_row.get("reason") or "unknown"] += _overlap_minutes(
            session_row.get("start"), session_row.get("end"), start, min(end, now)
        )
    blocks = [b for b in _paired_app_blocks(lock_rows, tz)
              if b.get("start") and b["start"].date() == day]
    app_limit_hits = Counter(b["package"] for b in blocks if b.get("why") == "limit")
    by_reason = Counter(s.get("reason") or "unknown" for s in day_locks)

    day_requests = [r for r in requests if r.get("day") == day.isoformat()]
    made = len(day_requests)
    granted = sum(1 for r in day_requests if r.get("status") == "granted")
    declined = sum(1 for r in day_requests if r.get("status") == "declined")
    expired = sum(1 for r in day_requests if r.get("status") == "expired")
    pending = sum(1 for r in day_requests if r.get("status") == "pending")
    latencies = [
        (r["decided"] - r["created"]).total_seconds()
        for r in day_requests
        if r.get("decided") and r.get("created")
    ]

    day_unlocks = [u for u in unlocks if (u.get("_at") and u["_at"].date() == day)]
    by_kind = Counter(str(u.get("kind") or "unknown") for u in day_unlocks)
    by_parent = Counter(str(u.get("parent") or "unknown") for u in day_unlocks if u.get("parent"))

    grants = []
    for u in day_unlocks:
        grant = {k: v for k, v in u.items() if not k.startswith("_")}
        grant["used_minutes"] = _grant_usage_minutes(grant, usage_in, tz)
        grants.append(grant)
    extra_min = sum(int(g.get("minutes") or 0) for g in grants)
    extra_used = sum(int(g.get("used_minutes") or 0) for g in grants)

    bedtime = parse_hhmm(str(rules.get("bedtime_start") or ""))
    first = _epoch(usage_in["first_use"], tz)
    last = _epoch(usage_in["last_use"], tz)
    near = sum(1 for stamp in (first, last) if _near_bedtime(stamp, bedtime))
    near += sum(1 for r in day_requests if _near_bedtime(r.get("created"), bedtime))

    top_apps = [{"package": a["package"], "minutes": round(a["millis"] / 60000)}
                for a in usage_in["apps"][:5]]
    return {
        "day": day.isoformat(),
        "timezone": str(tz),
        "limit_min": limit,
        "used_min": used_min,
        "over_min": max(0, used_min - limit) if limit is not None else 0,
        "under_min": max(0, limit - used_min) if limit is not None else 0,
        "extra_min": extra_min,
        "extra_used_min": extra_used,
        "extra_count": len(grants),
        "requests_made": made,
        "requests_granted": granted,
        "requests_declined": declined,
        "requests_expired": expired,
        "requests_pending": pending,
        "avg_decision_s": round(sum(latencies) / len(latencies)) if latencies else None,
        "locks": len(day_locks),
        "locked_minutes": locked_minutes,
        "app_blocks": len(blocks),
        "locks_by_reason": dict(by_reason),
        "reason_minutes": dict(reason_minutes),
        "unlocks_by_kind": dict(by_kind),
        "unlocks_by_parent": dict(by_parent),
        "app_limit_hits": dict(app_limit_hits),
        "top_apps": top_apps,
        "first_use": _iso(first) if first else None,
        "last_use": _iso(last) if last else None,
        "bedtime_attempts": near,
        "usage_reported": bool(usage_in["reported"]),
        "device_seen": bool(seen),
        "data_issue": bool(seen and not usage_in["reported"]),
        "extra_grants": grants,
    }


def _row_values(row: dict[str, Any]) -> dict[str, Any]:
    """JSON-encode the columns that are objects, leaving the rest as is."""
    out = dict(row)
    for key in ("locks_by_reason", "reason_minutes", "unlocks_by_kind", "unlocks_by_parent",
                "app_limit_hits", "top_apps", "extra_grants"):
        out[key] = json.dumps(out.get(key) or ([] if key in ("top_apps", "extra_grants") else {}))
    return out


def refresh(
    session: Session,
    username: str,
    *,
    rules: dict[str, Any],
    usage_days: list[dict[str, Any]],
    tz: tzinfo,
    now: datetime,
    days: int,
) -> list[ScreenTimeMetric]:
    """Recompute the visible window for one child, keeping old days cheap.

    Yesterday and earlier are final once written; today is recomputed on every
    read (and by the midnight pass), so a parent sees the day as it happens.
    """
    today = now.astimezone(tz).date()
    first_day = today - timedelta(days=days - 1)
    cutoff = _day_start(first_day, tz).isoformat()
    usage_by_day = {str(d.get("day")): d for d in usage_days if isinstance(d, dict) and d.get("day")}

    rows = session.exec(
        select(DeviceEvent).where(
            DeviceEvent.username == username,
            DeviceEvent.at >= cutoff,
            DeviceEvent.event.in_((
                "lock_started", "lock_ended", "app_blocked", "app_unblocked",
                "guardian_unlock", SEEN_EVENT,
            )),
        ).order_by(DeviceEvent.at.asc())
    ).all()
    events = [{"event": r.event, "at": r.at, "device_key": r.device_key, "extra": _event_extra(r)}
              for r in rows]
    unlocks: list[dict[str, Any]] = []
    seen_days: set[str] = set()
    for event in events:
        if event["event"] == "guardian_unlock":
            extra = event["extra"]
            extra["_at"] = _at(event["at"], tz)
            unlocks.append(extra)
        elif event["event"] == SEEN_EVENT:
            parsed = _at(event["at"], tz)
            if parsed:
                seen_days.add(parsed.date().isoformat())

    start_iso = f"{first_day.isoformat()}T00:00:00"
    screen_requests = session.exec(
        select(ScreenTimeRequest).where(
            ScreenTimeRequest.username == username,
            ScreenTimeRequest.day >= first_day.isoformat(),
        )
    ).all()
    unlock_requests = session.exec(
        select(GuardUnlockRequest).where(
            GuardUnlockRequest.username == username,
            GuardUnlockRequest.created_at >= start_iso,
        )
    ).all()
    requests = _request_rows(list(screen_requests), list(unlock_requests), tz)

    out: list[ScreenTimeMetric] = []
    for offset in range(days):
        day = first_day + timedelta(days=offset)
        existing = session.exec(
            select(ScreenTimeMetric).where(
                ScreenTimeMetric.username == username, ScreenTimeMetric.day == day.isoformat()
            )
        ).first()
        if existing is not None and existing.final and day < today:
            out.append(existing)
            continue
        values = build_day(
            day, tz=tz, rules=rules, usage=usage_by_day.get(day.isoformat()),
            requests=requests, lock_rows=events, unlocks=unlocks,
            seen=day.isoformat() in seen_days, now=now,
        )
        metric = existing or ScreenTimeMetric(username=username, day=day.isoformat())
        for key, value in _row_values(values).items():
            if key != "day" and hasattr(metric, key):
                setattr(metric, key, value)
        metric.final = day < today
        metric.generated_at = now.isoformat()
        session.add(metric)
        out.append(metric)
    session.commit()
    keep_from = (today - timedelta(days=METRICS_RETENTION_DAYS)).isoformat()
    session.exec(
        delete(ScreenTimeMetric).where(
            ScreenTimeMetric.username == username, ScreenTimeMetric.day < keep_from
        )
    )
    session.commit()
    return out


def _metric_read(row: ScreenTimeMetric) -> dict[str, Any]:
    def load(value: str, empty: Any) -> Any:
        try:
            parsed = json.loads(value or "")
            return parsed if isinstance(parsed, type(empty)) else empty
        except (TypeError, ValueError):
            return empty

    return {
        "day": row.day, "limit_min": row.limit_min, "used_min": row.used_min,
        "over_min": row.over_min, "under_min": row.under_min,
        "extra_min": row.extra_min, "extra_used_min": row.extra_used_min, "extra_count": row.extra_count,
        "requests_made": row.requests_made, "requests_granted": row.requests_granted,
        "requests_declined": row.requests_declined, "requests_expired": row.requests_expired,
        "requests_pending": row.requests_pending, "avg_decision_s": row.avg_decision_s,
        "locks": row.locks, "locked_minutes": row.locked_minutes, "app_blocks": row.app_blocks,
        "locks_by_reason": load(row.locks_by_reason, {}),
        "reason_minutes": load(row.reason_minutes, {}),
        "unlocks_by_kind": load(row.unlocks_by_kind, {}),
        "unlocks_by_parent": load(row.unlocks_by_parent, {}), "app_limit_hits": load(row.app_limit_hits, {}),
        "top_apps": load(row.top_apps, []), "first_use": row.first_use, "last_use": row.last_use,
        "bedtime_attempts": row.bedtime_attempts, "usage_reported": row.usage_reported,
        "device_seen": row.device_seen, "data_issue": row.data_issue,
        "extra_grants": load(row.extra_grants, []),
    }


def metrics_rows(rows: list[ScreenTimeMetric]) -> list[dict[str, Any]]:
    return [_metric_read(row) for row in rows]


def summarize(rows: list[ScreenTimeMetric]) -> dict[str, Any]:
    days = metrics_rows(rows)
    used = [d["used_min"] for d in days]
    extras = [d["extra_min"] for d in days]
    requests = sum(d["requests_made"] for d in days)
    decided = sum(d["requests_granted"] + d["requests_declined"] for d in days)
    latencies = [d["avg_decision_s"] for d in days if d["avg_decision_s"] is not None]
    by_reason: Counter[str] = Counter()
    reason_minutes: Counter[str] = Counter()
    by_kind: Counter[str] = Counter()
    by_parent: Counter[str] = Counter()
    apps: Counter[str] = Counter()
    for d in days:
        by_reason.update(d["locks_by_reason"])
        reason_minutes.update(d["reason_minutes"])
        by_kind.update(d["unlocks_by_kind"])
        by_parent.update(d["unlocks_by_parent"])
        apps.update(d["app_limit_hits"])
    return {
        "days": len(days),
        "avg_used_min": round(sum(used) / len(used)) if used else 0,
        "avg_extra_min": round(sum(extras) / len(extras), 1) if extras else 0,
        "extra_min": sum(extras),
        "requests_made": requests,
        "requests_granted": sum(d["requests_granted"] for d in days),
        "requests_declined": sum(d["requests_declined"] for d in days),
        "requests_expired": sum(d["requests_expired"] for d in days),
        "requests_pending": sum(d["requests_pending"] for d in days),
        "approval_rate": round(sum(d["requests_granted"] for d in days) / decided, 2) if decided else None,
        "avg_decision_s": round(sum(latencies) / len(latencies)) if latencies else None,
        "locks": sum(d["locks"] for d in days),
        "locked_minutes": sum(d["locked_minutes"] for d in days),
        "locks_by_reason": dict(by_reason),
        "reason_minutes": dict(reason_minutes),
        "unlocks_by_kind": dict(by_kind),
        "unlocks_by_parent": dict(by_parent),
        "app_limit_hits": dict(apps),
        "data_issues": [d["day"] for d in days if d["data_issue"]],
        "extra_used_min": sum(d["extra_used_min"] for d in days),
    }


def _suggest_limit(values: list[int]) -> int:
    value = statistics.median(values) if values else 0
    return max(SUGGEST_ROUND_MIN, int(round(value / SUGGEST_ROUND_MIN) * SUGGEST_ROUND_MIN))


def build_insights(rows: list[ScreenTimeMetric], *, rules: dict[str, Any], name: str,
                   device_word: str, days: int) -> list[dict[str, Any]]:
    """Plain suggestions with the numbers behind them; never applied here."""
    data = metrics_rows(rows)
    insights: list[dict[str, Any]] = []

    limited = [d for d in data if d["limit_min"] is not None]
    hits = [d for d in limited if d["used_min"] >= (d["limit_min"] or 0)]
    if limited:
        with_extra = [d for d in hits if d["extra_min"] > 0]
        share = len(hits) / len(limited)
        current = statistics.median([d["limit_min"] or 0 for d in limited])
        if len(hits) >= 3 and share >= 0.4:
            target = _suggest_limit([d["used_min"] + d["extra_min"] for d in hits])
            if target > current:
                insights.append({
                    "id": "limit_fit", "tone": "amber", "action": {"type": "limit", "minutes": target},
                    "title": f"Consider raising {name}'s daily limit",
                    "detail": (
                        f"{name} hit their limit {len(hits)} of the last {len(limited)} days"
                        + (f" and got extra time on {len(with_extra)} of them" if with_extra else "")
                        + f" — consider {target // 60}h {target % 60:02d}m."
                    ),
                    "numbers": {"hit_days": len(hits), "days": len(limited), "extra_days": len(with_extra),
                                "current_limit_min": int(current), "suggested_limit_min": target},
                })
        elif share <= 0.2 and statistics.median([d["used_min"] for d in limited]) <= current / 2:
            insights.append({
                "id": "limit_room", "tone": "slate",
                "title": f"{name} rarely uses more than half their limit",
                "detail": f"Across {len(limited)} days, {name} used a median of "
                          f"{round(statistics.median([d['used_min'] for d in limited]))} min of their daily limit.",
                "numbers": {"days": len(limited), "hit_days": len(hits)},
            })

    limits = rules.get("app_limits") if isinstance(rules.get("app_limits"), dict) else {}
    hits_by_app: Counter[str] = Counter()
    for d in data:
        hits_by_app.update(d["app_limit_hits"])
    for package in list(limits)[:3]:
        count = hits_by_app.get(package, 0)
        if count == 0:
            insights.append({
                "id": f"app_limit_{package}", "tone": "slate",
                "title": f"{package} limit reached 0 times in {days} days",
                "detail": f"The app limit was never the thing that stopped {name}. It could be lowered, or removed.",
                "numbers": {"package": package, "reached": 0, "days": days},
            })
        elif count >= max(3, days // 2):
            insights.append({
                "id": f"app_limit_{package}", "tone": "amber",
                "title": f"{package} reaches its limit often",
                "detail": f"{package} hit its own limit {count} times in {days} days.",
                "numbers": {"package": package, "reached": count, "days": days},
            })

    bedtime = sum(d["bedtime_attempts"] for d in data)
    if bedtime:
        insights.append({
            "id": "bedtime_pressure", "tone": "amber",
            "title": "Screen time is pushing against bedtime",
            "detail": f"{bedtime} unlock request{'s' if bedtime != 1 else ''} or use attempt"
                      f"{'s' if bedtime != 1 else ''} landed within 30 minutes of bedtime in the last {days} days.",
            "numbers": {"attempts": bedtime, "days": days},
        })

    parents: Counter[str] = Counter()
    for d in data:
        parents.update(d["unlocks_by_parent"])
    summary = summarize(rows)
    if parents:
        busiest, count = parents.most_common(1)[0]
        response = summary["avg_decision_s"]
        per_week = round(count / max(1, days) * 7, 1)
        insights.append({
            "id": "parent_load", "tone": "slate",
            "title": f"{busiest} unlocks most often",
            "detail": f"{busiest} unlocked {count} time{'s' if count != 1 else ''} in {days} days"
                      f" (about {per_week} a week)"
                      + (f", answering in about {round((response or 0) / 60)} min on average." if response is not None else "."),
            "numbers": {"parent": busiest, "unlocks": count, "per_week": per_week,
                        "avg_decision_s": response, "days": days},
        })
    if summary["requests_expired"]:
        insights.append({
            "id": "unanswered", "tone": "amber",
            "title": "Some requests went unanswered",
            "detail": f"{summary['requests_expired']} request{'s' if summary['requests_expired'] != 1 else ''} "
                      f"expired without an answer in the last {days} days.",
            "numbers": {"expired": summary["requests_expired"], "days": days},
        })

    issues = summary["data_issues"]
    if issues:
        examples = ", ".join(issues[-3:])
        insights.append({
            "id": "data_health", "tone": "rose",
            "title": f"Usage isn't reaching Jarvis from {name}'s {device_word}",
            "detail": f"No screen time arrived on {examples}"
                      + (" and more" if len(issues) > 3 else "")
                      + f", while the {device_word} was still checking in. The usual cause is Usage Access being switched off.",
            "numbers": {"days": len(issues), "examples": issues[-5:]},
        })
    return insights


async def run(engine: Any, fetch_usage: Any) -> None:
    """Finalise yesterday just after local midnight and keep today fresh.

    Reading the rollup on demand already recomputes today; this pass makes the
    day final even when nobody opens the page, so a parent's next visit is
    cheap and a missed telemetry reading stays visible.
    """
    import asyncio

    from services.common import household_tz

    while True:
        try:
            tz = household_tz.zoneinfo()
        except Exception:
            tz = datetime.now().astimezone().tzinfo
        now = datetime.now(tz)
        tomorrow = datetime.combine(now.date() + timedelta(days=1), time(0, 5), tz)
        await asyncio.sleep(max(60, (tomorrow - now).total_seconds()))
        try:
            with Session(engine) as session:
                minors = [u for u in session.exec(select(User)).all()
                          if (u.family_role or "other") in ("child", "teen")]
                for user in minors:
                    with Session(engine) as work:
                        rules = rules_for(work, user.username)
                        usage = await fetch_usage(user.username, 3)
                        refresh(work, user.username, rules=rules, usage_days=usage,
                                tz=tz, now=datetime.now(tz), days=2)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("the screen-time metrics pass failed")


def rules_for(session: Session, username: str) -> dict[str, Any]:
    row = session.get(ScreenRules, username)
    try:
        value = json.loads(row.data) if row and row.data else {}
    except (TypeError, ValueError):
        value = {}
    return value if isinstance(value, dict) else {}


def device_word(session: Session, username: str) -> str:
    """What the person carries, for a plain sentence about their device."""
    kinds = session.exec(
        select(Device.kind).where(Device.owner_username == username, Device.revoked == False)  # noqa: E712
    ).all()
    kinds = [k for k in kinds if k in ("phone", "tablet")]
    if not kinds:
        return "device"
    return "tablet" if kinds == ["tablet"] else "phone"
