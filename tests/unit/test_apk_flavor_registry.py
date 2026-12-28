"""Contract checks for the machine-readable APK flavor registry.

flavors.json is the single source of truth for Jarvis APK product flavors:
build.gradle reads it at configuration time, and this file guards drift
between the registry, the Gradle build, resource overrides, CI and docs.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
ANDROID = ROOT / "services/ui/android"
REGISTRY = ANDROID / "flavors.json"
BUILD_GRADLE = ANDROID / "app/build.gradle"
CI_WORKFLOW = ROOT / ".github/workflows/android-build.yml"
DOC = ROOT / "docs/ANDROID_APK_FLAVORS.md"

EXPECTED_SUFFIXES = {"full": "", "beloved": ".beloved", "family": ".family", "bible": ".bible", "kiosk": ".kiosk"}
EXPECTED_ROUTES = {"full": "", "beloved": "/beloved", "family": "/family", "bible": "/bible", "kiosk": ""}


def _registry() -> dict:
    return json.loads(REGISTRY.read_text(encoding="utf-8"))


def test_registry_is_well_formed_and_matches_expected_flavors():
    registry = _registry()
    assert registry["dimension"] == "app"
    assert registry["default"] == "full"
    assert set(registry["flavors"]) == set(EXPECTED_SUFFIXES)
    for slug, spec in registry["flavors"].items():
        assert spec["applicationIdSuffix"] == EXPECTED_SUFFIXES[slug], slug
        assert spec["route"] == EXPECTED_ROUTES[slug], slug
        assert spec["displayName"], slug
        assert re.fullmatch(r"#[0-9a-fA-F]{6}", spec["launcherBackground"]), slug


def test_gradle_builds_flavors_from_the_registry():
    text = BUILD_GRADLE.read_text(encoding="utf-8")
    assert '"flavors.json"' in text
    assert "flavorRegistry" in text
    assert "flavorRegistry.flavors.each" in text
    # The literal per-flavor suffix set must not be re-hardcoded in the build file.
    assert "applicationIdSuffix \".beloved\"" not in text
    assert "applicationIdSuffix \".family\"" not in text
    assert "applicationIdSuffix \".kiosk\"" not in text


def test_strings_files_match_the_registry():
    registry = _registry()
    for slug, spec in registry["flavors"].items():
        path = ANDROID / "app/src" / slug / "res/values/strings.xml"
        if slug == "full":
            path = ANDROID / "app/src/main/res/values/strings.xml"
        text = path.read_text(encoding="utf-8")
        assert f'<string name="jarvis_app_flavor">{slug}</string>' in text
        route = re.search(r'<string name="jarvis_default_start_route">(.*?)</string>', text, re.DOTALL)
        assert route is not None and route.group(1) == spec["route"], slug
        assert f'<string name="app_name">{spec["displayName"]}</string>' in text, slug


def test_launcher_background_overrides_exist_and_differ_from_full():
    registry = _registry()
    main = (ANDROID / "app/src/main/res/values/ic_launcher_background.xml").read_text(encoding="utf-8")
    main_match = re.search(r'<color name="ic_launcher_background">(.*?)</color>', main, re.DOTALL)
    assert main_match, "main launcher background color not found"
    main_color = main_match.group(1).strip().lower()
    assert main_color == registry["flavors"]["full"]["launcherBackground"].lower()
    for slug, spec in registry["flavors"].items():
        if slug == "full":
            continue  # full keeps the main resource
        path = ANDROID / "app/src" / slug / "res/values/ic_launcher_background.xml"
        text = path.read_text(encoding="utf-8")
        match = re.search(r'<color name="ic_launcher_background">(.*?)</color>', text, re.DOTALL)
        assert match, slug
        assert match.group(1).strip().lower() == spec["launcherBackground"].lower(), slug
        assert match.group(1).strip().lower() != main_color, slug


def test_each_flavor_xml_file_is_well_formed():
    registry = _registry()
    dirs = [ANDROID / "app/src" / slug for slug in registry["flavors"] if slug != "full"]
    for flavor_dir in dirs:
        for xml_file in flavor_dir.rglob("*.xml"):
            ET.parse(xml_file)  # raises on malformed XML


def test_ci_flavor_choices_match_the_registry():
    registry = _registry()
    ci = CI_WORKFLOW.read_text(encoding="utf-8")
    choices_match = re.search(r"flavor:\s*\n\s*description:[^\n]*\n\s*required: false\n\s*default: '?(?P<default>[^']+)'?\n\s*type: choice\n\s*options:\n(?P<options>(?:\s*-\s*\S+\n)+)", ci)
    assert choices_match, "flavor choice block not found in android-build.yml"
    options = re.findall(r"^\s*-\s*(\S+)", choices_match.group("options"), re.MULTILINE)
    assert set(options) == set(registry["flavors"])
    assert choices_match.group("default") == registry["default"]


def test_docs_describe_the_mechanism():
    doc = DOC.read_text(encoding="utf-8")
    for term in ("flavors.json", "launcher", "manifest overlay", "notification channel", "deep link"):
        assert term.lower() in doc.lower(), term
