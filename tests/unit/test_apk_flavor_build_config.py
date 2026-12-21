"""Build-config checks for standalone split APK flavors.

These tests verify the Android flavor wiring stays parameterized and does not
drift into household-specific values. They read source files only (no Gradle
runtime required).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
BUILD_GRADLE = ROOT / "services/ui/android/app/build.gradle"
STRINGS_MAIN = ROOT / "services/ui/android/app/src/main/res/values/strings.xml"
SCRIPTS = ROOT / "scripts/build_android_apk.sh"
FLAVORS = ("full", "beloved", "family", "kiosk")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_gradle_declares_expected_flavors_and_dimension():
    text = _read(BUILD_GRADLE)
    assert 'flavorDimensions += "app"' in text
    for flavor in FLAVORS:
        assert re.search(rf"\b{re.escape(flavor)}\s*\{{", text), flavor
    # Non-full flavors must have distinct applicationId suffixes.
    suffixes = re.findall(r'applicationIdSuffix\s+"(\.[a-z0-9._-]+)"', text)
    assert len(suffixes) == len(set(suffixes))
    assert set(suffixes) == {".beloved", ".family", ".kiosk"}


def test_main_strings_define_flavor_defaults():
    text = _read(STRINGS_MAIN)
    assert '<string name="jarvis_app_flavor">full</string>' in text
    assert '<string name="jarvis_default_start_route"></string>' in text
    # Existing full-app identity remains the default.
    assert '<string name="app_name">Jarvis OS</string>' in text


def test_flavor_string_overrides_exist_and_are_safe():
    for flavor in FLAVORS:
        if flavor == "full":
            continue
        path = ROOT / f"services/ui/android/app/src/{flavor}/res/values/strings.xml"
        text = _read(path)
        assert f'<string name="jarvis_app_flavor">{flavor}</string>' in text
        # Start route is either empty or an absolute in-app route.
        m = re.search(r'<string name="jarvis_default_start_route">(.*?)</string>', text)
        assert m, flavor
        route = m.group(1)
        assert route == "" or route.startswith("/")
        # No household/personal values: only generic product naming.
        lowered = text.lower()
        for banned in ("brimley", "samuel", "password", "token", "secret"):
            assert banned not in lowered


def test_build_script_is_parameterized_and_mentions_flavors():
    text = _read(SCRIPTS)
    assert "--flavor" in text
    assert "--type" in text
    assert "assemble${FLAVOR_CAP}${TYPE_CAP}" in text
    # Script must not pin a household-specific server/name.
    lowered = text.lower()
    for banned in ("brimley", "samuel", "password", "token", "secret"):
        assert banned not in lowered


def test_companion_apk_handoff_wired_in_android_manifest_and_plugin():
    manifest = _read(ROOT / "services/ui/android/app/src/main/AndroidManifest.xml")
    plugin = _read(ROOT / "services/ui/android/app/src/main/java/com/jarvisos/app/DeviceInfoPlugin.java")
    for pkg in ("com.jarvisos.app.beloved", "com.jarvisos.app.family", "com.jarvisos.app.kiosk"):
        assert pkg in manifest
        assert pkg in plugin
    assert "launchCompanionApp" in plugin
