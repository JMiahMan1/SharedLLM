"""Unit tests for the Phase 9 SSRF-safe seed retailer extractor."""
from __future__ import annotations

import json

import pytest

from services.garden.seed_retailer import (
    _extract_json_ld,
    _extract_microdata,
    _is_allowed_host,
    _normalize_key,
    _validate_ssrf,
    is_ssrf_safe,
    parse_paste_text,
)


def test_ssrf_allowlist_and_env_extras(monkeypatch):
    assert _is_allowed_host("rareseeds.com")
    assert _is_allowed_host("www.rareseeds.com")
    assert _is_allowed_host("johnnyseeds.com")
    assert not _is_allowed_host("127.0.0.1")
    assert not _is_allowed_host("localhost")
    assert not _is_allowed_host("192.168.1.1")
    assert not _is_allowed_host("::1")
    assert not _is_allowed_host("unlisted-example.com")

    monkeypatch.setenv("GARDEN_SEED_RETAILER_DOMAINS", "myregionalseeds.org, www.customseeds.net")
    assert _is_allowed_host("myregionalseeds.org")
    assert _is_allowed_host("customseeds.net")


def test_validate_ssrf_rules():
    assert _validate_ssrf("https://www.rareseeds.com/tomato-cherokee-purple/")
    with pytest.raises(ValueError):
        _validate_ssrf("https://user:pass@rareseeds.com/seeds")
    with pytest.raises(ValueError):
        _validate_ssrf("http://rareseeds.com/seeds")
    with pytest.raises(ValueError):
        _validate_ssrf("https://127.0.0.1/admin")
    with pytest.raises(ValueError):
        _validate_ssrf("https://evil.example.com/seeds")
    assert is_ssrf_safe("https://www.rareseeds.com/seeds")
    assert not is_ssrf_safe("http://rareseeds.com/seeds")


def test_normalize_key():
    assert _normalize_key("Cherokee Purple Tomato") == "cherokee_purple_tomato"
    assert _normalize_key("  Multi   Word   ") == "multi_word"
    assert _normalize_key("") == "custom_species"


def test_parse_paste_text_preserves_germ_days_and_valid_json():
    text = (
        'Organic heirloom tomato. Germination: 10-14 days at 70°F. '
        'Sowing depth: 1/4 inch. Days to maturity: 60-70. '
        'Sun requirement: full_sun. Flavor: "sweet & smoky" heirloom.'
    )
    fields = parse_paste_text(text)
    assert fields["germ_days_min"] == 10
    assert fields["germ_days_max"] == 14
    assert fields["germ_temp_min_f"] == 70.0
    assert fields["sowing_depth_in"] == 0.25
    assert fields["days_to_maturity"] == 70
    assert fields["sun_requirement"] == "full_sun"
    assert fields["organic"] is True
    assert fields["heirloom"] is True
    # Flavor JSON must be valid JSON even with embedded double quotes
    assert "sweet & smoky" in json.loads(fields["flavor_profile_json"])


def test_parse_paste_text_single_and_range_usda_zones():
    single = parse_paste_text("Hardy in USDA zone 7")
    assert single["usda_zone_min"] == 7
    assert single["usda_zone_max"] == 7

    zrange = parse_paste_text("USDA zone 5-9, home-saved pepper seeds")
    assert zrange["usda_zone_min"] == 5
    assert zrange["usda_zone_max"] == 9
    assert zrange["source"] == "home_saved"


def test_extract_json_ld_and_microdata():
    assert _extract_json_ld("<html><body>No LD</body></html>") is None
    html_ld = (
        '<html><head><script type="application/ld+json">'
        '{"@type": "Product", "name": "Cherokee Purple", "offers": {"price": "3.99"}}'
        "</script></head></html>"
    )
    parsed = _extract_json_ld(html_ld)
    assert isinstance(parsed, dict) and parsed["name"] == "Cherokee Purple"

    # Microdata must map each itemprop to its own value, NOT overwrite all keys with the first
    html_micro = (
        '<html><body>'
        '<meta itemprop="price" content="3.99">'
        '<meta itemprop="name" content="Brandywine Tomato">'
        "</body></html>"
    )
    micro = _extract_microdata(html_micro)
    assert micro is not None
    assert micro["price"] == "3.99"
    assert micro["price_cents"] == 399
    assert micro["name"] == "Brandywine Tomato"
    assert micro["cultivar_name"] == "Brandywine Tomato"
    assert "description" not in micro
