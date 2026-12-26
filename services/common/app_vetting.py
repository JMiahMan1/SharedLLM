"""App vetting: what a parent should know about the apps on a child's device.

Pure rules shared by identity (the age policy a parent edits), telemetry (which
apps to notify about) and the gateway (the Apps card and request cards):

- **Age policy.** A child's age (from the birth date a parent set) gives a
  default maximum content rating (``default_max_rating``); a parent may set a
  different maximum per child and mark single apps "always allow" or "always
  flag".
- **Assessment.** One app, its public Play listing (``play_listing``), the
  local model's review of it (``app_review``) and the policy give a verdict:
  why it is flagged (over the age limit, a parent's flag, each concern the
  review found, or for apps not on Google Play the permissions they hold),
  each with a level on content monitoring's scale (``concern_monitor.LEVELS``)
  so a parent's notify level applies exactly as it does for concerns.
- **Not used lately.** Apps with no recorded use for a parent-chosen number of
  days, as removal suggestions.

Nothing here guesses: an unknown rating or an unknown birth date is reported
as unknown, never as a default.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, date, datetime
from typing import Any

from services.common import app_security, concern_monitor
from services.common.screen_time import PERMISSION_GROUPS

#: Google Play's content ratings in the United States (IARC / ESRB labels),
#: least to most restricted. The server looks listings up with ``gl=US`` so
#: these are the labels it sees.
RATINGS = ("Everyone", "Everyone 10+", "Teen", "Mature 17+", "Adults only 18+")

#: The rating a child of each age may use by default (inclusive upper ages).
_AGE_BANDS = ((9, "Everyone"), (12, "Everyone 10+"), (16, "Teen"), (17, "Mature 17+"))
#: The youngest age each Play rating is for, to compare it with a Common Sense
#: Media age ("age 13+") and say which of the two is stricter.
RATING_MIN_AGE = {"Everyone": 0, "Everyone 10+": 10, "Teen": 13, "Mature 17+": 17, "Adults only 18+": 18}
#: The oldest Common Sense age a rating limit a parent chose allows (a parent
#: who allows Teen allows "age 16+").
RATING_MAX_AGE = {"Everyone": 9, "Everyone 10+": 12, "Teen": 16, "Mature 17+": 17, "Adults only 18+": 99}
#: Values of the device's ``apk_hash_state``.
APK_HASH_STATES = ("ok", "too_large", "unreadable", "deferred")
MAX_CERTS = 4

#: A parent's per-app choice: never flag it, or always flag it.
APP_OVERRIDES = ("allow", "flag")

#: Days without use before an app is suggested for removal.
DEFAULT_UNUSED_DAYS = 30
UNUSED_DAYS_RANGE = (7, 365)

#: What the local model may raise about an app, with a parent's label. A
#: self-harm concern is content monitoring's ALWAYS_ON category, so it notifies
#: whatever level a parent chose.
CONCERNS: dict[str, str] = {
    "contact_strangers": "Contact with strangers or chat",
    "affectionate": "Affectionate content",
    "violence": "Violence",
    "gambling": "Gambling or loot boxes",
    "scams": "Scams or predatory purchases",
    "ads": "Heavy ads",
    "data": "Data collection or location sharing",
    "horror": "Horror or frightening content",
    "drugs": "Drugs or alcohol",
    "self_harm": "Self-harm",
    "quality": "Bugs or poor quality",
}

#: Installers that are app stores (anything else, or none, is a sideload).
PLAY_INSTALLER = app_security.PLAY_INSTALLER
STORE_INSTALLERS = app_security.STORE_NAMES

#: Permissions that matter for an app nobody can look up: each group's level
#: and plain words. Contacts, texts and calls are about other people too.
PERMISSION_LEVELS: dict[str, tuple[str, str]] = {
    "location": ("high", "location"),
    "microphone": ("high", "the microphone"),
    "camera": ("medium", "the camera"),
    "contacts": ("high", "contacts"),
    "sms": ("high", "text messages"),
    "phone": ("high", "phone calls"),
    "photos": ("medium", "photos and videos"),
    "calendar": ("medium", "the calendar"),
    "nearby": ("medium", "nearby devices"),
}
assert set(PERMISSION_LEVELS) == set(PERMISSION_GROUPS)

LEVELS = concern_monitor.LEVELS
_PACKAGE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")
_ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def is_package(value: Any) -> bool:
    return isinstance(value, str) and len(value) <= 255 and bool(_PACKAGE.match(value))


# --- age policy -------------------------------------------------------------


def parse_birth_date(value: Any, today: date) -> date:
    """A birth date a parent typed, as a date; ValueError with the reason."""
    if not isinstance(value, str) or not _ISO_DAY.match(value.strip()):
        raise ValueError("birth_date must be YYYY-MM-DD")
    born = date.fromisoformat(value.strip())
    if born > today:
        raise ValueError("birth_date cannot be in the future")
    if born.year < today.year - 120:
        raise ValueError("birth_date is too long ago")
    return born


def age_on(born: date | None, today: date) -> int | None:
    if born is None:
        return None
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def default_max_rating(age: int | None) -> str | None:
    """The highest rating a child of ``age`` may use by default; None when the
    age is unknown (a parent has not set a birth date)."""
    if age is None:
        return None
    for upto, rating in _AGE_BANDS:
        if age <= upto:
            return rating
    return RATINGS[-1]


def rating_rank(rating: str | None) -> int | None:
    return RATINGS.index(rating) if rating in RATINGS else None


def clean_policy(raw: Any) -> dict[str, Any]:
    """The stored ``app_policy`` of a child's rules, with anything malformed
    left out (so an old or hand-edited row never breaks a read)."""
    raw = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {}
    if raw.get("max_rating") in RATINGS:
        out["max_rating"] = raw["max_rating"]
    apps = raw.get("apps") if isinstance(raw.get("apps"), dict) else {}
    out["apps"] = {p: m for p, m in apps.items() if is_package(p) and m in APP_OVERRIDES}
    days = raw.get("unused_days")
    low, high = UNUSED_DAYS_RANGE
    out["unused_days"] = days if isinstance(days, int) and not isinstance(days, bool) and low <= days <= high \
        else DEFAULT_UNUSED_DAYS
    for key in ("dismissed", "kept"):
        given = raw.get(key) if isinstance(raw.get(key), dict) else {}
        out[key] = {p: v for p, v in given.items() if is_package(p) and isinstance(v, str)}
    return out


def effective_policy(policy: Any, birth_date: str | None, today: date) -> dict[str, Any]:
    """The policy with the child's age and the rating limit worked out."""
    clean = clean_policy(policy)
    born = None
    if birth_date:
        try:
            born = parse_birth_date(birth_date, today)
        except ValueError:
            born = None
    age = age_on(born, today)
    default = default_max_rating(age)
    return {
        **clean,
        "birth_date": born.isoformat() if born else None,
        "age": age,
        "default_max_rating": default,
        "max_rating": clean.get("max_rating"),
        "effective_max_rating": clean.get("max_rating") or default,
    }


# --- inventory --------------------------------------------------------------


def clean_inventory_app(raw: Any) -> dict[str, Any] | None:
    """One app row a device reported, bounded; None when it is not an app."""
    if not isinstance(raw, dict) or not is_package(raw.get("package")):
        return None

    def ms(key: str) -> int | None:
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            return None
        return int(value)

    perms = raw.get("permissions") if isinstance(raw.get("permissions"), list) else []
    size = raw.get("size_bytes")
    installer = raw.get("installer")

    def words(key: str, allowed: tuple[str, ...]) -> list[str]:
        given = raw.get(key) if isinstance(raw.get(key), list) else []
        return sorted({w for w in given if w in allowed})

    certs = raw.get("cert_sha1") if isinstance(raw.get("cert_sha1"), list) else []
    apk_hash = app_security.clean_sha256(raw.get("apk_sha256"))
    hash_state = "ok" if apk_hash else (raw.get("apk_hash_state") if raw.get("apk_hash_state") in APK_HASH_STATES[1:]
                                        else None)
    return {
        "package": raw["package"],
        "label": str(raw.get("label") or "")[:120],
        "installer": installer if is_package(installer) else None,
        "first_install": ms("first_install"),
        "last_update": ms("last_update"),
        "last_used": ms("last_used"),
        "launchable": bool(raw.get("launchable", True)),
        "permissions": sorted({p for p in perms if p in PERMISSION_GROUPS}),
        "size_bytes": int(size) if isinstance(size, (int, float)) and not isinstance(size, bool) and size > 0 else None,
        # The security scan's inputs (app_security); absent from older APKs.
        "capabilities": words("capabilities", app_security.CAPABILITIES),
        "special_access": words("special_access", app_security.SPECIAL_ACCESS),
        "cert_sha1": sorted({c for c in (app_security.clean_sha1(x) for x in certs) if c})[:MAX_CERTS],
        "apk_sha256": apk_hash,
        "apk_hash_state": hash_state,
    }


def merge_inventories(devices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every device's apps as one list per package: a phone and a tablet with
    the same game is one row naming both, last used on either."""
    merged: dict[str, dict[str, Any]] = {}
    for device in devices:
        key = str(device.get("device") or "")
        for app in device.get("apps") or []:
            row = merged.get(app["package"])
            if row is None:
                merged[app["package"]] = {**app, "devices": [key], "usage_access": bool(device.get("usage_access")),
                                          "apk_hashes": [app["apk_sha256"]] if app.get("apk_sha256") else []}
                continue
            row["devices"].append(key)
            row["label"] = row["label"] or app.get("label") or ""
            row["installer"] = row.get("installer") or app.get("installer")
            row["launchable"] = row["launchable"] or app.get("launchable", False)
            row["permissions"] = sorted(set(row["permissions"]) | set(app.get("permissions") or []))
            row["usage_access"] = row["usage_access"] or bool(device.get("usage_access"))
            for list_key in ("capabilities", "special_access", "cert_sha1"):
                row[list_key] = sorted(set(row.get(list_key) or []) | set(app.get(list_key) or []))
            if app.get("apk_sha256"):
                row["apk_hashes"] = sorted(set(row["apk_hashes"]) | {app["apk_sha256"]})
                row["apk_sha256"] = row.get("apk_sha256") or app["apk_sha256"]
            row["apk_hash_state"] = "ok" if row["apk_hashes"] else (row.get("apk_hash_state") or app.get("apk_hash_state"))
            for key_name, pick in (("first_install", min), ("last_update", max), ("last_used", max), ("size_bytes", max)):
                values = [v for v in (row.get(key_name), app.get(key_name)) if v is not None]
                row[key_name] = pick(values) if values else None
    return sorted(merged.values(), key=lambda a: (a["label"] or a["package"]).lower())


# --- assessment -------------------------------------------------------------


def max_level(levels: list[str]) -> str | None:
    known = [lv for lv in levels if lv in LEVELS]
    return max(known, key=LEVELS.index) if known else None


def passes(level: str | None, category: str, notify_level: str | None) -> bool:
    """Whether a flag at ``level`` reaches a parent who chose ``notify_level``
    (content monitoring's rule: self-harm always does)."""
    if level is None:
        return False
    return concern_monitor.pages_parent({"category": category, "level": level}, notify_level)


def installer_name(installer: str | None) -> str | None:
    return STORE_INSTALLERS.get(installer or "")


def age_assessment(rating: str | None, common_sense: dict[str, Any] | None,
                   policy: dict[str, Any]) -> dict[str, Any]:
    """Whether the app is over the child's age limit, by the Play (IARC)
    rating and by Common Sense Media's age, the stricter of the two deciding.

    Play's rating is compared with the rating limit. Common Sense's age is
    compared with the child's age, or, when a parent chose a rating limit,
    with the oldest age that limit covers (``RATING_MAX_AGE``). The stricter
    source is the one that puts the app at the older age; on a tie Play's
    rating speaks. ``source`` names it; ``over_age`` is None when the
    deciding source cannot be compared (no birth date and no limit).
    """
    limit = policy.get("effective_max_rating")
    rank, limit_rank = rating_rank(rating), rating_rank(limit)
    play_over = None if rank is None or limit_rank is None else rank > limit_rank
    cs_age = (common_sense or {}).get("age") if isinstance((common_sense or {}).get("age"), int) else None
    if policy.get("max_rating") in RATING_MAX_AGE:
        cs_limit: int | None = RATING_MAX_AGE[policy["max_rating"]]
    else:
        cs_limit = policy.get("age") if isinstance(policy.get("age"), int) else None
    cs_over = None if cs_age is None or cs_limit is None else cs_age > cs_limit
    play_age = RATING_MIN_AGE.get(rating or "")
    if cs_age is not None and (play_age is None or cs_age > play_age):
        source, over = "common_sense", cs_over
        text = f"Common Sense Media says age {cs_age}+, above the limit of {cs_limit}" if cs_over else None
    elif play_age is not None:
        source, over = "play", play_over
        text = f"Rated {rating}, above the {limit} limit" if play_over else None
    else:
        source, over, text = None, None, None
    return {
        "over_age": over, "source": source, "text": text,
        "play_over_age": play_over, "common_sense_age": cs_age, "common_sense_limit": cs_limit,
        "common_sense_over_age": cs_over,
    }


def _common_sense_view(entry: dict[str, Any]) -> dict[str, Any]:
    """What the card shows of the Common Sense lookup: its state and, when a
    review was found, the review."""
    status = entry.get("status") or "checking"
    out: dict[str, Any] = {"status": status, "reason": entry.get("reason")}
    if status == "found":
        out.update(entry.get("review") or {})
    return out


def _flag_name(flag: dict[str, Any]) -> str:
    return f"{flag['reason']}:{flag['category']}:{flag['level']}"


def _known_harmful(flags: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The flags a parent's yes does not cover: the app matched a list of known
    malware or stalkerware, which nobody knew when they said it."""
    return [f for f in flags if f["reason"] in ("malware", "stalkerware")]


def _lasting_facts(flags: list[dict[str, Any]]) -> list[str]:
    """What names a verdict, so a parent who kept an app is asked again only
    when something about the app changed. The model reads the reviews anew each
    week and words or grades its concerns differently each time, so of those
    only a severe one, or one that always reaches parents (self-harm), counts;
    the rest are together one plain "concern" when there is nothing else."""
    facts = [_flag_name(f) for f in flags if f["reason"] != "concern" or f["level"] == "severe"
             or f["category"] in concern_monitor.ALWAYS_ON]
    return facts or (["concern"] if flags else [])


def _fingerprint(names: list[str]) -> str:
    return hashlib.sha256("|".join(sorted(names)).encode()).hexdigest()[:16] if names else ""


def assess(
    app: dict[str, Any],
    catalog: dict[str, Any] | None,
    policy: dict[str, Any],
    own_package: str | None = None,
) -> dict[str, Any]:
    """One app's verdict for one child.

    ``app`` is an inventory row (or ``{"package", "label"}`` for an app asked
    for but not installed); ``catalog`` is telemetry's entry for the package
    (``{"listing": {...}, "review": {...}}``) or None when it was never looked
    up; ``policy`` is :func:`effective_policy`. The verdict carries every flag
    with its level; who it reaches is decided per parent (:func:`flagged_for`).
    The app's ``malware_check`` (telemetry's MalwareBazaar state) and the
    device's report feed the security scan (``app_security``); Jarvis itself
    (``own_package``) is never scanned.
    """
    package = app["package"]
    listing_entry = (catalog or {}).get("listing") or {}
    review_entry = (catalog or {}).get("review") or {}
    lookup = listing_entry.get("status") or "checking"
    listing = listing_entry.get("listing") if lookup == "found" else None
    review = review_entry if review_entry.get("status") == "ready" and (
        listing is None or review_entry.get("listing_hash") == listing_entry.get("hash")) else None

    rating = (listing or {}).get("content_rating")
    limit = policy.get("effective_max_rating")
    cs_entry = (catalog or {}).get("common_sense") or {}
    common_sense = _common_sense_view(cs_entry) if cs_entry else None
    age = age_assessment(rating, cs_entry.get("review") if cs_entry.get("status") == "found" else None, policy)
    over_age = age["over_age"]
    override = (policy.get("apps") or {}).get(package)

    flags: list[dict[str, Any]] = []
    if over_age:
        flags.append({
            "reason": "over_age", "category": "rating", "level": "high", "source": age["source"],
            "text": age["text"],
        })
    if override == "flag":
        flags.append({"reason": "parent_flag", "category": "parent", "level": "high", "text": "A parent marked it to watch"})
    concerns = []
    for concern in (review or {}).get("concerns") or []:
        label = CONCERNS.get(concern.get("category") or "")
        if not label or concern.get("severity") not in LEVELS:
            continue
        concerns.append({**concern, "label": label})
        flags.append({
            "reason": "concern", "category": concern["category"], "level": concern["severity"],
            "text": concern.get("why") or label,
        })
    findings = app_security.scan(app, app.get("malware_check"), own_package)
    security_flags = app_security.flags(app, findings)
    flags.extend(security_flags)
    if lookup == "not_on_play":
        held = [g for g in app.get("permissions") or [] if g in PERMISSION_LEVELS]
        if held:
            level = max_level([PERMISSION_LEVELS[g][0] for g in held])
            words = ", ".join(PERMISSION_LEVELS[g][1] for g in held)
            flags.append({
                "reason": "permissions", "category": "data", "level": level,
                "text": f"Not on Google Play, and it can use {words}",
            })
        # Only an installed app says where it came from ("installer" absent:
        # an app asked for, not on the device yet).
        if "installer" in app and installer_name(app.get("installer")) is None \
                and not any(f["reason"] == "sideloaded_risky" for f in security_flags):
            flags.append({
                "reason": "sideloaded", "category": "data", "level": "medium",
                "text": "Installed from outside an app store",
            })

    level = max_level([f["level"] for f in (_known_harmful(flags) if override == "allow" else flags)])
    fingerprint = _fingerprint(_lasting_facts(flags))
    # How verdicts were named before the model's own opinions were left out: an
    # app kept, or told about, under the old name stays so.
    earlier_fingerprint = _fingerprint([_flag_name(f) for f in flags])
    dismissed = bool(fingerprint) and (policy.get("dismissed") or {}).get(package) in (fingerprint, earlier_fingerprint)

    if lookup == "found" and review is None:
        review_state = review_entry.get("status") or "checking"
    else:
        review_state = "ready" if review else ("not_needed" if lookup != "found" else "checking")

    return {
        "package": package,
        "label": app.get("label") or (listing or {}).get("title") or package,
        "lookup": lookup,
        "lookup_reason": listing_entry.get("reason"),
        "review_state": review_state,
        "review_reason": review_entry.get("reason") if review is None else None,
        "title": (listing or {}).get("title"),
        "developer": (listing or {}).get("developer"),
        "rating": rating,
        "rating_descriptors": (listing or {}).get("content_descriptors") or [],
        "interactive": (listing or {}).get("interactive_elements") or [],
        "limit": limit,
        "over_age": over_age,
        "ads": (listing or {}).get("contains_ads"),
        "in_app_purchases": (listing or {}).get("in_app_purchases"),
        "data_safety": (listing or {}).get("data_safety") or {},
        "stars": (listing or {}).get("score"),
        "installs": (listing or {}).get("installs"),
        "summary": (review or {}).get("summary"),
        "concerns": concerns,
        "flags": flags,
        "level": level,
        "override": override,
        "fingerprint": fingerprint,
        "earlier_fingerprint": earlier_fingerprint,
        "dismissed": dismissed,
        "store": installer_name(app.get("installer")),
        "age_source": age["source"],
        "common_sense": common_sense,
        "common_sense_over_age": age["common_sense_over_age"],
        "common_sense_limit": age["common_sense_limit"],
        "play_over_age": age["play_over_age"],
        "review_excerpts": (review or {}).get("excerpts") or [],
        "reviews_read": (listing or {}).get("reviews_read") or {},
        "security": findings,
        # The worst of the findings and of the flags they make (a sideloaded
        # app with switched-on access is severe though each finding is not).
        "security_level": max_level([f["severity"] for f in findings] + [f["level"] for f in security_flags]),
        "malware_check": app.get("malware_check") if own_package is None or package != own_package else None,
    }


def fact_words(verdict: dict[str, Any]) -> str:
    """The listing's plain facts a parent weighs: ads, purchases, chat."""
    facts = []
    if verdict.get("ads"):
        facts.append("ads")
    if verdict.get("in_app_purchases"):
        facts.append("in-app purchases")
    interactive = [w for w in verdict.get("interactive") or [] if "purchase" not in w.lower()]
    words = ("Has " + " and ".join(facts)) if facts else ""
    if interactive:
        words = (words + "; " if words else "") + ", ".join(interactive)
    return words


def verdict_line(verdict: dict[str, Any]) -> str:
    """One or two sentences for a notice about a requested app."""
    if verdict.get("lookup") in (None, "pending", "checking"):
        return "Jarvis is checking its Play listing and reviews."
    parts = []
    if verdict.get("lookup") == "not_on_play":
        parts.append("Not on Google Play, so judged on its permissions")
    elif verdict.get("lookup") in ("error", "off"):
        parts.append("Its Play listing could not be checked")
    cs = verdict.get("common_sense") or {}
    if verdict.get("age_source") == "common_sense" and verdict.get("over_age"):
        parts.append(f"Common Sense Media says age {cs.get('age')}+, above the limit of {verdict.get('common_sense_limit')}")
    elif verdict.get("rating"):
        limit = verdict.get("limit")
        if verdict.get("over_age"):
            parts.append(f"Rated {verdict['rating']}, above the {limit} limit")
        elif limit:
            parts.append(f"Rated {verdict['rating']}, within the {limit} limit")
        else:
            parts.append(f"Rated {verdict['rating']} (set a birth date to compare)")
    if cs.get("status") == "found" and verdict.get("age_source") != "common_sense":
        parts.append(f"Common Sense Media says age {cs.get('age')}+")
    security = [f for f in verdict.get("security") or [] if f.get("severity") == "severe"]
    if security:
        parts.append(security[0]["text"])
    concerns = [c["label"] for c in verdict.get("concerns") or []][:3]
    if concerns:
        parts.append("Watch for: " + ", ".join(concerns))
    elif verdict.get("review_state") == "ready":
        parts.append("The review found nothing to worry about")
    elif verdict.get("review_state") in ("failed", "no_model"):
        parts.append("The local review could not be made")
    facts = fact_words(verdict)
    if facts:
        parts.append(facts)
    return ". ".join(p.rstrip(".") for p in parts) + "."


def flagged_for(verdict: dict[str, Any], notify_level: str | None) -> list[dict[str, Any]]:
    """The flags one parent should see first: the age limit and their own
    flags always, a concern when it reaches their notify level. For an app a
    parent allowed, only that it turned out to be known malware."""
    if verdict.get("override") == "allow":
        return _known_harmful(verdict.get("flags") or [])
    return [
        f for f in verdict.get("flags") or []
        if f["reason"] in ("over_age", "parent_flag") or passes(f["level"], str(f.get("category") or ""), notify_level)
    ]


def notifies(verdict: dict[str, Any], notify_level: str | None) -> list[dict[str, Any]]:
    """The flags that notify one parent now: those that reach their level (a
    parent at "off" hears only about self-harm), unless they kept the app."""
    if verdict.get("dismissed"):
        return []
    flags = verdict.get("flags") or []
    if verdict.get("override") == "allow":
        flags = _known_harmful(flags)
    return [f for f in flags if passes(f["level"], str(f.get("category") or ""), notify_level)]


def sort_for_parent(verdicts: list[dict[str, Any]], notify_level: str | None) -> list[dict[str, Any]]:
    """Questionable apps first (most serious first), then everything else by name."""
    def key(v: dict[str, Any]):
        mine = [] if v.get("dismissed") else flagged_for(v, notify_level)
        worst = max_level([f["level"] for f in mine])
        return (0 if mine else 1, -(LEVELS.index(worst) if worst else -1), (v.get("label") or "").lower())
    return sorted(verdicts, key=key)


# --- not used lately --------------------------------------------------------


def unused_apps(apps: list[dict[str, Any]], policy: dict[str, Any], now_ms: int,
                own_package: str | None = None) -> list[dict[str, Any]]:
    """Apps not opened for ``policy["unused_days"]`` days, longest unused first.

    An app counts only when its last use is known, or when a device holding it
    reports usage access and has no use on record since an install older than
    the window (Android keeps about two years of history). Without usage
    access nothing is suggested: no use on record would mean nothing then. A
    parent's "keep" hides a suggestion until the app is used again.
    """
    days = policy.get("unused_days") or DEFAULT_UNUSED_DAYS
    window = days * 86_400_000
    kept = policy.get("kept") or {}
    out = []
    for app in apps:
        if app["package"] == own_package or not app.get("launchable", True):
            continue
        last = app.get("last_used")
        if last is not None:
            if now_ms - last < window:
                continue
        elif not (app.get("usage_access") and app.get("first_install") and now_ms - app["first_install"] >= window):
            continue
        kept_at = kept.get(app["package"])
        if kept_at and (last is None or _iso_ms(kept_at) >= last):
            continue
        out.append({
            "package": app["package"],
            "label": app.get("label") or app["package"],
            "last_used": last,
            "first_install": app.get("first_install"),
            "size_bytes": app.get("size_bytes"),
            "days_unused": (now_ms - (last or app["first_install"])) // 86_400_000,
            "never_used": last is None,
            "devices": app.get("devices") or [],
        })
    return sorted(out, key=lambda a: -a["days_unused"])


def _iso_ms(value: str) -> int:
    try:
        when = datetime.fromisoformat(value)
    except ValueError:
        return 0
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return int(when.timestamp() * 1000)
