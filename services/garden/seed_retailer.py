"""SSRF-safe seed retailer extractor and viability clock for Jarvis Garden (Phase 9).

Provides:
  * Domain allowlisted extraction from major/regional seed retailers (rareseeds.com
    / Baker Creek first, plus configurable others via GARDEN_SEED_RETAILER_DOMAINS).
  * Generic JSON-LD/HTML + LLM parser for any allowlisted URL.
  * Paste-text / seed-packet photo fallback with reviewable drafts.
  * Species-based seed viability decay clock with paper-towel test overrides.
  * Never auto-saves unreviewed data: all extractions return drafts for user review.
"""
from __future__ import annotations

import contextlib
import ipaddress
import json
import logging
import os
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import aiohttp

log = logging.getLogger("garden.seed_retailer")

# --------------------------------------------------------------------------- SSRF-safe public HTTP

#: Strict timeout for all external HTTP lookups.
_RETAILER_TIMEOUT = 15.0

#: Always-allowed seed retailer domains. Additional domains can be configured via
#: GARDEN_SEED_RETAILER_DOMAINS (comma-separated lowercased hostnames).
_ALLOWED_RETAILER_DOMAINS: set[str] = {
    "rareseeds.com",
    "johnnyseeds.com",
    "botanicalinterests.com",
    "seedsavers.org",
    "territorialseed.com",
    "highmowingseeds.com",
    "burpee.com",
    "migardener.com",
    "trueleafmarket.com",
    "southernexposure.com",
}

#: Programmatic extra domains (combined with env GARDEN_SEED_RETAILER_DOMAINS).
_ALLOWED_EXTRA_DOMAINS: set[str] = set()


def _parse_extra_domains(env_value: str | None) -> set[str]:
    """Parse comma-separated extra domains from an env var string."""
    if not env_value:
        return set()
    out: set[str] = set()
    for raw in env_value.split(","):
        host = raw.strip().lower()
        if host.startswith("www."):
            host = host[4:]
        if host:
            out.add(host)
    return out


def _is_private_or_ip(hostname: str) -> bool:
    """Return True if *hostname* is an IP literal or local/reserved host."""
    clean = hostname.strip().lower().strip("[]")
    if clean in {"localhost", "localhost.localdomain"} or clean.endswith(".local") or clean.endswith(".internal"):
        return True
    try:
        ipaddress.ip_address(clean)
        return True
    except ValueError:
        return False


def _is_allowed_host(hostname: str | None) -> bool:
    """Return True if *hostname* is on the allowlisted retailer domain list."""
    if not hostname:
        return False
    host = hostname.lower().strip()
    if _is_private_or_ip(host):
        return False
    if host.startswith("www."):
        host = host[4:]
    if host in _ALLOWED_RETAILER_DOMAINS or host in _ALLOWED_EXTRA_DOMAINS:
        return True
    env_extras = _parse_extra_domains(os.getenv("GARDEN_SEED_RETAILER_DOMAINS"))
    return host in env_extras


def _validate_ssrf(url: str) -> str:
    """Validate URL against SSRF rules; return the cleaned URL or raise ValueError.

    Rules:
      - Must be https://
      - No credentials (username/password) in URL
      - Hostname must not be an IP literal or local host
      - Hostname must be on the allowlist (built-in seed retailers + configured extras)
    """
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme != "https":
        raise ValueError(f"Only https:// URLs are allowed; got scheme: {parsed.scheme}")
    if parsed.username or parsed.password:
        raise ValueError("URL credentials (username/password) are not allowed (SSRF risk).")
    hostname = parsed.hostname
    if not hostname or not _is_allowed_host(hostname):
        raise ValueError(
            f"Hostname {hostname!r} is not on the allowed retailer domain list. "
            "Allowed: rareseeds.com, built-in seed retailers, and GARDEN_SEED_RETAILER_DOMAINS."
        )
    return cleaned


def is_ssrf_safe(url: str) -> bool:
    """Quick check: is *url* allowed for retailer extraction?"""
    try:
        _validate_ssrf(url)
        return True
    except ValueError:
        return False


# --------------------------------------------------------------------------- Seed viability decay clock

#: Approximate good-storage shelf life (years) by common crop keyword.
_SHELF_LIFE_YEARS: list[tuple[tuple[str, ...], int]] = [
    (("onion", "allium", "leek", "chive", "shallot", "parsnip", "parsley", "spinach", "okra", "corn"), 2),
    (("pepper", "capsicum", "chili", "chile", "carrot", "celery", "bean", "pea", "dill", "fennel", "cilantro", "coriander"), 3),
    (("tomato", "solanum", "eggplant", "aubergine", "lettuce", "basil", "beet", "chard", "swiss_chard", "squash", "pumpkin", "zucchini", "melon", "watermelon", "cucumber", "cabbage", "broccoli", "kale", "radish", "turnip", "cauliflower"), 5),
]


def expected_shelf_life_years(species_ref: str | None) -> int:
    """Return expected seed shelf life in years for a species key."""
    key = (species_ref or "").strip().lower()
    for keywords, years in _SHELF_LIFE_YEARS:
        if any(word in key for word in keywords):
            return years
    return 3


def compute_viability_estimate(
    *,
    species_ref: str | None,
    lot_year: str | None,
    viability_test_pct: float | None = None,
    viability_tested_at: str | None = None,
    now_year: int | None = None,
) -> tuple[float | None, str]:
    """Estimate current germination viability percentage and status label.

    If a paper-towel germination test was recorded within the last 12 months
    (or if no lot_year is known), the measured ``viability_test_pct`` wins.
    Otherwise applies a species-aware decay curve from ``lot_year``.
    """
    current_year = now_year or datetime.now(UTC).year

    if viability_test_pct is not None:
        recent_test = True
        if viability_tested_at:
            with contextlib.suppress(ValueError, TypeError):
                tested_year = int(str(viability_tested_at).strip()[:4])
                recent_test = (current_year - tested_year) <= 1
        if recent_test or not lot_year:
            pct = round(max(0.0, min(100.0, float(viability_test_pct))), 1)
            return pct, _viability_label(pct)

    if not lot_year:
        return None, "unknown"

    m = re.search(r"(19|20)\d{2}", str(lot_year))
    if not m:
        return None, "unknown"
    pack_year = int(m.group(0))
    age = max(0, current_year - pack_year)
    shelf = expected_shelf_life_years(species_ref)

    if age == 0:
        pct = 95.0
    elif age <= shelf:
        # Linear gentle decay from 95% down to 70% across the nominal shelf life.
        pct = 95.0 - (25.0 * (age / shelf))
    else:
        # Faster decline past nominal shelf life (~15% per extra year, floor 10%).
        pct = max(10.0, 70.0 - 15.0 * (age - shelf))

    pct = round(pct, 1)
    return pct, _viability_label(pct)


def _viability_label(pct: float) -> str:
    if pct >= 80.0:
        return "fresh"
    if pct >= 60.0:
        return "aging"
    if pct >= 35.0:
        return "test_recommended"
    return "expired"


# --------------------------------------------------------------------------- Retailer extraction

RetailerDraft = dict[str, Any]


def _extract_json_ld(html: str) -> dict[str, Any] | list[Any] | None:
    """Extract the first valid JSON-LD block from ``<script type="application/ld+json">``."""
    for m in re.finditer(
        r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html,
        re.DOTALL | re.IGNORECASE,
    ):
        try:
            parsed = json.loads(m.group(1))
            if isinstance(parsed, (dict, list)):
                return parsed
        except (json.JSONDecodeError, ValueError):
            log.info("[seed_retailer] JSON-LD block present but not valid JSON")
    return None


def _extract_microdata(html: str) -> dict[str, Any] | None:
    """Extract microdata ``itemprop`` attributes matching specific product keys."""
    data: dict[str, Any] = {}
    wanted = {"name", "description", "price", "sku", "brand"}

    for pattern in (
        r'itemprop=["\']([^"\']+)["\'][^>]{0,200}?content=["\']([^"\']*)["\']',
        r'content=["\']([^"\']*)["\'][^>]{0,200}?itemprop=["\']([^"\']+)["\']',
    ):
        for match in re.finditer(pattern, html, re.IGNORECASE):
            if pattern.startswith("itemprop"):
                prop, val = match.group(1).strip().lower(), match.group(2).strip()
            else:
                val, prop = match.group(1).strip(), match.group(2).strip().lower()
            if prop in wanted and prop not in data and val:
                data[prop] = val

    if not data:
        return None
    if "name" in data and "cultivar_name" not in data:
        data["cultivar_name"] = data["name"]
    if "price" in data:
        with contextlib.suppress(ValueError, TypeError):
            data["price_cents"] = round(float(re.sub(r"[^0-9.]", "", data["price"])) * 100)
    return data


def _domain_for_url(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


async def _fetch_html(url: str, *, client: aiohttp.ClientSession | None = None) -> tuple[str | None, str | None]:
    """Fetch HTML over verified HTTPS without following cross-host redirects."""
    if client is not None:
        return await _fetch_html_with_session(client, url)
    timeout = aiohttp.ClientTimeout(total=_RETAILER_TIMEOUT)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        return await _fetch_html_with_session(session, url)


async def _fetch_html_with_session(session: aiohttp.ClientSession, url: str) -> tuple[str | None, str | None]:
    try:
        async with session.get(url, allow_redirects=False) as resp:
            if resp.status != 200:
                log.info("[seed_retailer] %s returned HTTP %s", _domain_for_url(url), resp.status)
                return None, f"HTTP {resp.status}"
            return await resp.text(), None
    except aiohttp.ClientError as exc:
        log.info("[seed_retailer] Client error fetching %s: %s", _domain_for_url(url), exc)
        return None, str(exc)


async def extract_rareseeds(
    url: str,
    *,
    client: aiohttp.ClientSession | None = None,
) -> RetailerDraft:
    """Extract seed packet data from a Baker Creek (rareseeds.com) product page.

    Returns a reviewable draft dict; nothing is auto-saved.
    """
    cleaned = _validate_ssrf(url)
    html, err = await _fetch_html(cleaned, client=client)
    if err or not html:
        return _fallback_draft(
            source="retailer_import",
            retailer=_domain_for_url(cleaned) or "rareseeds.com",
            product_url=cleaned,
            error=err or "Empty response",
        )

    json_ld = _extract_json_ld(html)
    if json_ld:
        draft = _build_draft_from_json_ld(json_ld)
        if draft.get("cultivar_name"):
            draft.setdefault("retailer", _domain_for_url(cleaned) or "rareseeds.com")
            draft.setdefault("product_url", cleaned)
            draft["source"] = "retailer_import"
            return draft

    micro = _extract_microdata(html) or {}
    heuristics = _build_draft_from_heuristics(html, cleaned)
    merged = {**micro, **heuristics}
    if merged.get("cultivar_name"):
        merged.setdefault("species_ref", _normalize_key(str(merged["cultivar_name"])))
        merged.setdefault("retailer", _domain_for_url(cleaned) or "rareseeds.com")
        merged.setdefault("product_url", cleaned)
        merged["source"] = "retailer_import"
        return merged

    return _fallback_draft(
        source="retailer_import",
        retailer=_domain_for_url(cleaned) or "rareseeds.com",
        product_url=cleaned,
        error="No recognisable data on page",
    )


def _build_draft_from_json_ld(ld: dict[str, Any] | list[Any]) -> RetailerDraft:
    """Build a seed packet draft from a JSON-LD block."""
    draft: RetailerDraft = {}
    node: Any = ld
    if isinstance(node, list):
        node = next((item for item in node if isinstance(item, dict) and item.get("@type") == "Product"), node[0] if node else {})
    if not isinstance(node, dict):
        return draft

    for key in ("name", "description", "sku", "brand"):
        if key in node:
            draft[key] = node[key]

    offer = node.get("offers") or node.get("ItemOffer") or {}
    if isinstance(offer, list):
        offer = offer[0] if offer else {}
    if isinstance(offer, dict):
        price = offer.get("price")
        if price is not None:
            with contextlib.suppress(ValueError, TypeError):
                draft["price_cents"] = round(float(price) * 100)

    if node.get("name"):
        draft["cultivar_name"] = str(node["name"]).strip()
        draft["species_ref"] = _normalize_key(draft["cultivar_name"])

    return draft


def _build_draft_from_heuristics(html: str, url: str) -> RetailerDraft:
    """Build a seed packet draft from heuristic text extraction of HTML."""
    draft: RetailerDraft = {}

    title_m = re.search(r"<title>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    if title_m:
        title = re.sub(r"\s*\|\s*rareseeds.*$", "", title_m.group(1), flags=re.IGNORECASE).strip()
        if title:
            draft["cultivar_name"] = title
            draft["species_ref"] = _normalize_key(title)

    price_m = re.search(r"\$(\d+(?:\.\d{1,2})?)", html)
    if price_m:
        with contextlib.suppress(ValueError, TypeError):
            draft["price_cents"] = round(float(price_m.group(1)) * 100)

    for pattern in (r"days?\s+to\s+maturity\s*[:=]\s*(\d+)", r"maturity\s*[:=]\s*(\d+)"):
        m = re.search(pattern, html, re.IGNORECASE)
        if m:
            with contextlib.suppress(ValueError, TypeError):
                draft["days_to_maturity"] = int(m.group(1))
            break

    for pattern in (r"sun\s+requirement\s*[:=]\s*(\w+)", r"light\s*[:=]\s*(\w+)"):
        m = re.search(pattern, html, re.IGNORECASE)
        if m:
            val = m.group(1).lower()
            mapping = {"sun": "full_sun", "partial": "partial_shade", "shade": "shade"}
            draft["sun_requirement"] = val if val in {"full_sun", "partial_shade", "shade"} else mapping.get(val, val)
            break

    if draft:
        draft.setdefault("retailer", _domain_for_url(url))
        draft.setdefault("product_url", url)

    return draft


def _fallback_draft(
    *,
    source: str = "retailer_import",
    error: str | None = None,
    **kwargs: Any,
) -> RetailerDraft:
    """Return a minimal reviewable draft when extraction yields nothing useful."""
    draft: RetailerDraft = {
        "cultivar_name": kwargs.get("cultivar_name"),
        "species_ref": kwargs.get("species_ref"),
        "retailer": kwargs.get("retailer", "rareseeds.com"),
        "product_url": kwargs.get("product_url"),
        "source": source,
    }
    if error:
        draft["_extraction_error"] = error
    return draft


# --------------------------------------------------------------------------- Generic URL extractor (JSON-LD/HTML + LLM)


async def extract_from_url(
    url: str,
    *,
    client: aiohttp.ClientSession | None = None,
    use_llm: bool = True,
) -> RetailerDraft:
    """Extract seed packet data from an allowlisted URL (JSON-LD/HTML + optional LLM).

    Always returns a reviewable draft; nothing is auto-saved.
    ``source`` is one of:
      - ``"json_ld"`` (JSON-LD structured data found)
      - ``"heuristic"`` (microdata/heuristic text patterns found)
      - ``"llm_draft"`` (LLM-assisted extraction)
      - ``"retailer_import"`` (fallback when nothing structured was found)
    """
    cleaned = _validate_ssrf(url)
    domain = _domain_for_url(cleaned)
    html, err = await _fetch_html(cleaned, client=client)
    if err or not html:
        return _fallback_draft(
            source="retailer_import",
            retailer=domain,
            product_url=cleaned,
            error=err or "Empty response",
        )

    json_ld = _extract_json_ld(html)
    if json_ld:
        draft = _build_draft_from_json_ld(json_ld)
        if draft.get("cultivar_name"):
            draft.setdefault("retailer", domain)
            draft.setdefault("product_url", cleaned)
            draft["source"] = "json_ld"
            return draft

    micro = _extract_microdata(html) or {}
    heuristics = _build_draft_from_heuristics(html, cleaned)
    merged = {**micro, **heuristics}
    if merged.get("cultivar_name"):
        merged.setdefault("species_ref", _normalize_key(str(merged["cultivar_name"])))
        merged.setdefault("retailer", domain)
        merged.setdefault("product_url", cleaned)
        merged["source"] = "heuristic"
        return merged

    if use_llm:
        llm_draft = await _llm_draft_from_page(html, cleaned)
        if llm_draft:
            llm_draft.setdefault("retailer", domain)
            llm_draft.setdefault("product_url", cleaned)
            llm_draft["source"] = "llm_draft"
            return llm_draft

    return _fallback_draft(
        source="retailer_import",
        retailer=domain,
        product_url=cleaned,
        error="No recognisable data on page",
    )


async def _llm_draft_from_page(html: str, url: str) -> RetailerDraft | None:
    """Ask the gateway LLM to draft a seed packet profile from page content.

    Returns a dict compatible with SeedPacketIn, or None when unavailable.
    """
    from services.common.http import get_client
    from services.config import GATEWAY_INTERNAL_URL, INTERNAL_SECRET

    gateway = GATEWAY_INTERNAL_URL or os.getenv("GATEWAY_URL") or "http://gateway:11435"
    body = {
        "model": None,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are Jarvis, a household gardening assistant. Extract seed packet "
                    "information from the given HTML page content. Return ONLY a JSON object with keys: "
                    "cultivar_name, species_ref, retailer, product_url, price_cents, days_to_maturity, "
                    "sun_requirement (full_sun|partial_shade|shade), usda_zone_min, usda_zone_max, "
                    "care_tips, harvest_tips, flavor_profile_json, culinary_uses_json, nutrition_highlights_json. "
                    "Use null for unknown fields."
                ),
            },
            {
                "role": "user",
                "content": f"URL: {url}\nHTML (truncated to 8000 chars):\n{html[:8000]}",
            },
        ],
        "temperature": 0.2,
        "queue_timeout": 30.0,
        "source": "shared-llm/garden",
    }

    try:
        http = get_client()
        async with http.post(
            f"{gateway.rstrip('/')}/api/internal/llm/complete",
            json=body,
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=30.0,
        ) as resp:
            if resp.status != 200:
                log.warning("[seed_retailer] LLM draft HTTP %s", resp.status)
                return None
            data = await resp.json(content_type=None)
    except Exception as exc:
        log.warning("[seed_retailer] LLM draft unavailable: %s", exc)
        return None

    text = (data or {}).get("content") or ""
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        draft = json.loads(m.group(0))
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(draft, dict) or not draft.get("cultivar_name"):
        return None
    return draft


# --------------------------------------------------------------------------- Paste-text / seed-packet photo fallback

PasteFields = dict[str, Any]


def parse_paste_text(text: str) -> PasteFields:
    """Parse free-text pasted from a seed packet or photo OCR into reviewable fields."""
    fields: PasteFields = {}

    # Germination days & optional temperature
    m_range = re.search(r"germination\s*[:\-]\s*(\d+)\s*[-]\s*(\d+)\s*days?", text, re.IGNORECASE)
    if m_range:
        fields["germ_days_min"] = int(m_range.group(1))
        fields["germ_days_max"] = int(m_range.group(2))
    else:
        m_single = re.search(r"germination\s*[:\-]\s*(\d+)\s*days?", text, re.IGNORECASE)
        if m_single:
            fields["germ_days_min"] = int(m_single.group(1))

    m_temp = re.search(
        r"germination[^\n]{0,40}?(?:at|with)\s*([\d.]+)(?:\s*[-]\s*([\d.]+))?\s*°?\s*f\b",
        text,
        re.IGNORECASE,
    )
    if m_temp:
        fields["germ_temp_min_f"] = float(m_temp.group(1))
        if m_temp.group(2):
            fields["germ_temp_max_f"] = float(m_temp.group(2))

    # Sowing depth
    m = re.search(r"sowing\s+depth\s*[:\-]\s*([\d./]+)", text, re.IGNORECASE)
    if not m:
        m = re.search(r"sow[^\n:]{0,15}depth\s*[:\-]\s*([\d./]+)", text, re.IGNORECASE)
    if not m:
        m = re.search(r"(\d+(?:/\d+)?)\s*inch(?:es)?\s*(?:deep|plant)", text, re.IGNORECASE)
    if not m:
        m = re.search(r"plant\s*([\d./]+)\s*inch", text, re.IGNORECASE)
    if m:
        num_str = m.group(1)
        if "/" in num_str:
            num, denom = num_str.split("/", 1)
            with contextlib.suppress(ValueError, ZeroDivisionError):
                fields["sowing_depth_in"] = float(num) / float(denom)
        else:
            with contextlib.suppress(ValueError):
                fields["sowing_depth_in"] = float(num_str)

    # Days to maturity (never clobber germ_days_min!)
    m = re.search(r"days?\s+to\s+maturity[^\n:]{0,15}[:\-]\s*(\d+)(?:\s*[-]\s*(\d+))?", text, re.IGNORECASE)
    if not m:
        m = re.search(r"maturity[^\n:]{0,15}[:\-]\s*(\d+)(?:\s*[-]\s*(\d+))?", text, re.IGNORECASE)
    if not m:
        m = re.search(r"(\d+)\s*days?\s+to\s+harvest", text, re.IGNORECASE)
    if m:
        fields["days_to_maturity"] = int(m.group(2) or m.group(1))

    # Sun requirement
    m = re.search(r"(?:sun|light)[^\n:]{0,15}[:\-]\s*(full[_\s]sun|partial[_\s]shade|shade)", text, re.IGNORECASE)
    if m:
        fields["sun_requirement"] = re.sub(r"\s+", "_", m.group(1).strip().lower())

    # Care / harvest tips
    care_m = re.search(r"care[^\n]{0,200}", text, re.IGNORECASE)
    if care_m:
        fields["care_tips"] = care_m.group(0).strip()[:500]

    harvest_m = re.search(r"harvest[^\n]{0,200}", text, re.IGNORECASE)
    if harvest_m:
        fields["harvest_tips"] = harvest_m.group(0).strip()[:500]

    # Properly JSON-encoded free-form notes
    flavor_m = re.search(r"flavor[^\n]{0,200}", text, re.IGNORECASE)
    if flavor_m:
        fields["flavor_profile_json"] = json.dumps(flavor_m.group(0).strip()[:200])

    culinary_m = re.search(r"(?:culinary|uses)[^\n]{0,200}", text, re.IGNORECASE)
    if culinary_m:
        fields["culinary_uses_json"] = json.dumps(culinary_m.group(0).strip()[:200])

    nutrition_m = re.search(r"nutrition[^\n]{0,200}", text, re.IGNORECASE)
    if nutrition_m:
        fields["nutrition_highlights_json"] = json.dumps(nutrition_m.group(0).strip()[:200])

    # USDA zones: range ("USDA zone 5-9") or single ("USDA zone 7")
    m = re.search(r"(?:usda\s+)?zones?\s*[:\-]?\s*(\d+)(?:\s*[-]\s*(\d+))?", text, re.IGNORECASE)
    if m:
        z_min = int(m.group(1))
        z_max = int(m.group(2)) if m.group(2) else z_min
        if 1 <= z_min <= 13 and 1 <= z_max <= 13:
            fields["usda_zone_min"] = min(z_min, z_max)
            fields["usda_zone_max"] = max(z_min, z_max)

    if re.search(r"\borganic\b", text, re.IGNORECASE):
        fields["organic"] = True
    if re.search(r"\bheirloom\b", text, re.IGNORECASE):
        fields["heirloom"] = True
    if re.search(r"\bopen[- ]pollinated\b", text, re.IGNORECASE):
        fields["open_pollinated"] = True

    if re.search(r"\bhome[- ]saved\b", text, re.IGNORECASE):
        fields["source"] = "home_saved"
    else:
        fields["source"] = "packet_photo"

    return fields


def _normalize_key(common_name: str) -> str:
    """Derive a stable key from a common name: lowercase, alnum+underscore."""
    key = re.sub(r"[^a-z0-9]+", "_", common_name.strip().lower()).strip("_")
    return key or "custom_species"
