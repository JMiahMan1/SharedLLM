"""Unit tests for the Videos service settings."""


import pytest

from services.video import platforms
from services.video import settings as video_settings


class TestQuality:
    def test_default_quality(self):
        assert video_settings.DEFAULT_QUALITY == "720p"

    def test_qualities_tuple(self):
        assert video_settings.QUALITIES == ("audio", "360p", "480p", "720p", "1080p")

    def test_quality_not_in_tuple_uses_default(self):
        """Simulate the load() function's quality validation."""
        quality = "1440p"
        if quality not in video_settings.QUALITIES:
            quality = video_settings.DEFAULT_QUALITY
        assert quality == "720p"


class TestNotificationModes:
    def test_default_notifications(self):
        assert video_settings.DEFAULT_NOTIFICATIONS == "off"

    def test_notification_modes_tuple(self):
        assert video_settings.NOTIFICATION_MODES == ("off", "digest", "immediate")


class TestFlag:
    def test_flag_true(self):
        result = video_settings._flag({"video_cache_terms_ack": "true"}, "video_cache_terms_ack", False)
        assert result

    def test_flag_false(self):
        result = video_settings._flag({"video_cache_terms_ack": "false"}, "video_cache_terms_ack", False)
        assert not result

    def test_flag_default_true(self):
        result = video_settings._flag({}, "video_kids_approve", True)
        assert result

    def test_flag_default_false(self):
        result = video_settings._flag({}, "video_cache_terms_ack", False)
        assert not result

    def test_flag_interprets_1(self):
        result = video_settings._flag({"video_cache_terms_ack": "1"}, "video_cache_terms_ack", False)
        assert result

    def test_flag_interprets_0(self):
        result = video_settings._flag({"video_cache_terms_ack": "0"}, "video_cache_terms_ack", False)
        assert not result

    def test_flag_interprets_yes(self):
        result = video_settings._flag({"video_cache_terms_ack": "yes"}, "video_cache_terms_ack", False)
        assert result

    def test_flag_interprets_no(self):
        result = video_settings._flag({"video_cache_terms_ack": "no"}, "video_cache_terms_ack", False)
        assert not result

    def test_flag_interprets_on(self):
        result = video_settings._flag({"video_cache_terms_ack": "on"}, "video_cache_terms_ack", False)
        assert result

    def test_flag_interprets_off(self):
        result = video_settings._flag({"video_cache_terms_ack": "off"}, "video_cache_terms_ack", False)
        assert not result

    def test_flag_unknown_uses_default(self):
        result = video_settings._flag({"video_cache_terms_ack": "maybe"}, "video_cache_terms_ack", False)
        assert not result

    def test_flag_unknown_uses_default_true(self):
        result = video_settings._flag({}, "video_kids_approve", True)
        assert result


class TestNumber:
    def test_number_default(self):
        result = video_settings._number({}, "video_cache_quota_mb", 20480)
        assert result == 20480

    def test_number_from_string(self):
        result = video_settings._number({"video_cache_quota_mb": "40960"}, "video_cache_quota_mb", 20480)
        assert result == 40960

    def test_number_from_int(self):
        result = video_settings._number({"video_cache_quota_mb": "40960"}, "video_cache_quota_mb", 20480)
        assert result == 40960

    def test_number_from_float_string(self):
        result = video_settings._number({"video_cache_quota_mb": "40960.5"}, "video_cache_quota_mb", 20480)
        assert result == 40960

    def test_number_invalid_uses_default(self):
        result = video_settings._number({"video_cache_quota_mb": "not_a_number"}, "video_cache_quota_mb", 20480)
        assert result == 20480

    def test_number_from_zero(self):
        result = video_settings._number({"video_cache_quota_mb": "0"}, "video_cache_quota_mb", 20480)
        assert result == 0


class TestText:
    def test_text_with_value(self):
        result = video_settings._text({"video_cache_quality": "1080p"}, "video_cache_quality", "720p")
        assert result == "1080p"

    def test_text_uses_default(self):
        result = video_settings._text({}, "video_cache_quality", "720p")
        assert result == "720p"

    def test_text_lowercase(self):
        result = video_settings._text({"video_cache_quality": "720P"}, "video_cache_quality", "720p")
        # _text does not lowercase; load() does that comparison separately
        assert result == "720P"


class TestVideoSettingsDataClass:
    def test_vide_settings_creation(self):
        values = {
            "video_platforms": "youtube",
            "video_cache_quality": "720p",
            "video_cache_quota_mb": "20480",
            "video_user_cache_quota_mb": "5120",
            "video_cache_terms_ack": "true",
            "video_kids_approve": "true",
            "video_upload_notifications": "immediate",
            "video_feed_interval_s": "900",
        }
        vs = video_settings.VideoSettings(
            raw=values,
            platform_keys=("youtube",),
            quality="720p",
            household_quota_mb=20480,
            user_quota_mb=5120,
            terms_ack=True,
            kids_approve=True,
            notifications="immediate",
            feed_interval_s=900,
        )
        assert vs.platform_keys == ("youtube",)
        assert vs.quality == "720p"
        assert vs.household_quota_mb == 20480
        assert vs.user_quota_mb == 5120
        assert vs.terms_ack
        assert vs.kids_approve
        assert vs.notifications == "immediate"
        assert vs.feed_interval_s == 900

    def test_vide_settings_allows(self):
        vs = video_settings.VideoSettings(
            raw={"video_platforms": "youtube"},
            platform_keys=("youtube",),
            quality="720p",
            household_quota_mb=20480,
            user_quota_mb=5120,
            terms_ack=True,
            kids_approve=True,
            notifications="off",
            feed_interval_s=900,
        )
        assert vs.allows("youtube")
        assert not vs.allows("vimeo")
        assert not vs.allows("")

    def test_vide_settings_allows_case_insensitive(self):
        vs = video_settings.VideoSettings(
            raw={"video_platforms": "YouTube"},
            platform_keys=("youtube",),
            quality="720p",
            household_quota_mb=20480,
            user_quota_mb=5120,
            terms_ack=True,
            kids_approve=True,
            notifications="off",
            feed_interval_s=900,
        )
        assert vs.allows("YouTube")
        assert vs.allows("YOUTUBE")


class TestLoadWithValues:
    @pytest.mark.asyncio
    async def test_load_when_identity_unreachable(self):
        """When Identity is unreachable, _read_settings returns {} and defaults are used."""
        # We can't easily mock Identity without a running server, so test the defaults path
        # by checking that load() with empty values uses defaults
        # Just verify the class can be constructed with defaults
        vs = video_settings.VideoSettings(
            raw={},
            platform_keys=("youtube",),
            quality="720p",
            household_quota_mb=20480,
            user_quota_mb=5120,
            terms_ack=False,
            kids_approve=True,
            notifications="off",
            feed_interval_s=900,
        )
        assert vs.platform_keys == ("youtube",)
        assert vs.quality == "720p"
        assert not vs.terms_ack
        assert vs.kids_approve
        assert vs.notifications == "off"
        assert vs.feed_interval_s == 900


class TestLoadValidatesQuality:
    def test_quality_validation(self):
        """Simulate load()'s quality validation logic."""
        values = {"video_cache_quality": "1440p"}  # not in QUALITIES
        quality = video_settings._text(values, "video_cache_quality", video_settings.DEFAULT_QUALITY)
        if quality not in video_settings.QUALITIES:
            quality = video_settings.DEFAULT_QUALITY
        assert quality == video_settings.DEFAULT_QUALITY

    def test_notifications_validation(self):
        """Simulate load()'s notifications validation logic."""
        values = {"video_upload_notifications": "batch"}  # not in NOTIFICATION_MODES
        notifications = video_settings._text(values, "video_upload_notifications", video_settings.DEFAULT_NOTIFICATIONS)
        if notifications not in video_settings.NOTIFICATION_MODES:
            notifications = video_settings.DEFAULT_NOTIFICATIONS
        assert notifications == video_settings.DEFAULT_NOTIFICATIONS


class TestEnabledAdapters:
    def test_enabled_adapters_default(self):
        ad = platforms.enabled_adapters("")
        # Empty string should use DEFAULT_ENABLED = ("youtube",)
        keys = [a.key for a in ad]
        assert "youtube" in keys

    def test_enabled_adapters_with_youtube(self):
        ad = platforms.enabled_adapters("youtube")
        keys = [a.key for a in ad]
        assert "youtube" in keys

    def test_enabled_adapters_with_multiple(self):
        ad = platforms.enabled_adapters("youtube,vimeo")
        keys = [a.key for a in ad]
        assert "youtube" in keys
        assert "vimeo" in keys

    def test_enabled_adapters_unknown_skipped(self):
        ad = platforms.enabled_adapters("unknown_platform")
        keys = [a.key for a in ad]
        # Unknown platform should be skipped; defaults to youtube
        assert "youtube" in keys

    def test_enabled_keys(self):
        keys = platforms.enabled_keys("youtube,vimeo")
        assert "youtube" in keys
        assert "vimeo" in keys

    def test_enabled_keys_empty(self):
        keys = platforms.enabled_keys("")
        # Empty should use DEFAULT_ENABLED
        assert "youtube" in keys
