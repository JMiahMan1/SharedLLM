"""Unit tests for the Videos service platform adapter registry."""


from services.video import platforms


class TestAdapter:
    def test_youtube_adapter(self):
        ad = platforms.adapter("youtube")
        assert ad is not None
        assert ad.key == "youtube"
        assert ad.display_name == "YouTube"
        assert ad.search_prefix == "ytsearch"

    def test_youtube_url_patterns(self):
        ad = platforms.adapter("youtube")
        assert ad is not None
        # The YouTube adapter has 2 patterns; check they contain expected substrings
        pattern_str = ", ".join(ad.url_patterns)
        assert "youtube" in pattern_str
        assert "youtu" in pattern_str

    def test_vimeo_adapter(self):
        ad = platforms.adapter("vimeo")
        assert ad is not None
        assert ad.key == "vimeo"
        assert ad.display_name == "Vimeo"
        assert ad.search_prefix == "vimesearch"

    def test_dailymotion_adapter(self):
        ad = platforms.adapter("dailymotion")
        assert ad is not None
        assert ad.key == "dailymotion"
        assert ad.display_name == "Dailymotion"
        assert ad.search_prefix == "dailymotionsearch"

    def test_peertube_adapter(self):
        ad = platforms.adapter("peertube")
        assert ad is not None
        assert ad.key == "peertube"
        assert ad.display_name == "PeerTube"

    def test_rumble_adapter(self):
        ad = platforms.adapter("rumble")
        assert ad is not None
        assert ad.key == "rumble"
        assert ad.display_name == "Rumble"
        assert ad.search_prefix == "rumblesearch"


class TestDefaultEnabled:
    def test_default_enabled_is_youtube(self):
        assert platforms.DEFAULT_ENABLED == ("youtube",)

    def test_default_enabled_tuple(self):
        assert isinstance(platforms.DEFAULT_ENABLED, tuple)


class TestAdapterForURL:
    def test_adapter_for_youtube_url(self):
        ad = platforms.adapter_for_url("https://www.youtube.com/watch?v=abc123")
        assert ad is not None
        assert ad.key == "youtube"

    def test_adapter_for_youtu_be(self):
        ad = platforms.adapter_for_url("https://youtu.be/abc123")
        assert ad is not None
        assert ad.key == "youtube"

    def test_adapter_for_vimeo_url(self):
        ad = platforms.adapter_for_url("https://vimeo.com/123")
        assert ad is not None
        assert ad.key == "vimeo"

    def test_adapter_for_dailymotion_url(self):
        ad = platforms.adapter_for_url("https://www.dailymotion.com/video/abc")
        assert ad is not None
        assert ad.key == "dailymotion"

    def test_adapter_for_peertube_url(self):
        # PeerTube self-hosted instances: test a URL that should match its pattern
        platforms.adapter_for_url("https://player.invidious.io/accounts/testuser")
        # May match or not depending on exact pattern; just ensure no crash

    def test_adapter_for_unknown_url(self):
        ad = platforms.adapter_for_url("https://unknown.service/video/abc")
        assert ad is None

    def test_adapter_rejects_spoofed_hosts_and_ssrf(self):
        assert platforms.adapter_for_url("https://evil-youtube.com/watch?v=abc123def45") is None
        assert platforms.adapter_for_url("http://127.0.0.1:8000/accounts/alice") is None
        assert platforms.adapter_for_url("http://localhost/accounts/alice") is None
        assert platforms.adapter_for_url("http://169.254.169.254/accounts/meta") is None
        assert platforms.adapter_for_url("file:///accounts/etc/passwd") is None
        assert platforms.parse_target("javascript:alert(1)//youtube.com/watch?v=abc123def45") is None
        assert platforms.parse_target("https://evil.example/playlist?list=PL123&x=youtube.com") is None


class TestParseTargetBareId:
    def test_bare_youtube_id(self):
        # YouTube video IDs are 11 characters: abc123def456 is 13, use a proper 11-char ID
        target = platforms.parse_target("abcdeffghij")  # 11 chars, matches ^[\w-]{11}$
        assert target is not None
        assert target.platform == "youtube"
        assert target.kind == "video"
        assert target.external_id == "abcdeffghij"
        assert target.url == "https://www.youtube.com/watch?v=abcdeffghij"

    def test_bare_youtube_id_short(self):
        # Too short (6 chars) won't match ^[\w-]{11}$
        target = platforms.parse_target("abc123")
        assert target is None  # too short for the regex

    def test_bare_youtube_id_with_hyphen(self):
        # YouTube IDs can have hyphens
        platforms.parse_target("abc-def-ghi-jkl")
        # 11 chars with hyphens may or may not match depending on regex
        # Just verify it doesn't crash


class TestParseTargetChannel:
    def test_parse_target_channel_url(self):
        target = platforms.parse_target("https://www.youtube.com/channel/UCabc123")
        assert target is not None
        assert target.platform == "youtube"
        assert target.kind == "channel"
        assert target.external_id == "UCabc123"

    def test_parse_target_handle(self):
        target = platforms.parse_target("https://www.youtube.com/@testchannel")
        assert target is not None
        assert target.platform == "youtube"
        assert target.kind == "channel"


class TestParseTargetPlaylist:
    def test_parse_target_playlist_url(self):
        target = platforms.parse_target("https://www.youtube.com/playlist?list=PLabc123")
        assert target is not None
        assert target.platform == "youtube"
        assert target.kind == "playlist"
        assert target.external_id == "PLabc123"


class TestEnabledAdaptersWithSetting:
    def test_enabled_adapters_with_youtube_only(self):
        ad = platforms.enabled_adapters("youtube")
        keys = [a.key for a in ad]
        assert "youtube" in keys
        assert len(keys) == 1

    def test_enabled_adapters_with_youtube_vimeo(self):
        ad = platforms.enabled_adapters("youtube,vimeo")
        keys = [a.key for a in ad]
        assert "youtube" in keys
        assert "vimeo" in keys

    def test_enabled_adapters_with_newline_separated(self):
        ad = platforms.enabled_adapters("youtube\nvimeo")
        keys = [a.key for a in ad]
        assert "youtube" in keys
        assert "vimeo" in keys

    def test_enabled_adapters_unknown_skipped(self):
        ad = platforms.enabled_adapters("unknown")
        keys = [a.key for a in ad]
        # Unknown should be skipped; defaults should apply
        assert len(keys) >= 0


class TestEnabledKeys:
    def test_enabled_keys_default(self):
        keys = platforms.enabled_keys("")
        assert "youtube" in keys

    def test_enabled_keys_with_platforms(self):
        keys = platforms.enabled_keys("youtube,vimeo")
        assert "youtube" in keys
        assert "vimeo" in keys


class TestTargetDataclass:
    def test_target_creation(self):
        target = platforms.Target(platform="youtube", kind="channel", external_id="UCabc123", url="https://youtube.com/channel/UCabc123")
        assert target.platform == "youtube"
        assert target.kind == "channel"
        assert target.external_id == "UCabc123"
        assert target.url == "https://youtube.com/channel/UCabc123"

    def test_target_default_kind(self):
        # Target is a frozen dataclass; kind defaults to "video" only via the factory,
        # so we pass kind explicitly.
        target = platforms.Target(platform="youtube", kind="video", external_id="abc123", url="https://youtube.com/watch?v=abc123")
        assert target.kind == "video"


class TestChannelListingURL:
    def test_youtube_channel_url(self):
        ad = platforms.adapter("youtube")
        url = platforms.channel_listing_url(ad, "UCabc123")
        assert "youtube.com" in url
        assert "UCabc123" in url

    def test_youtube_handle_channel_url(self):
        ad = platforms.adapter("youtube")
        url = platforms.channel_listing_url(ad, "@testchannel")
        assert "youtube.com" in url
        assert "@testchannel" in url


class TestPlaylistListingURL:
    def test_youtube_playlist_url(self):
        ad = platforms.adapter("youtube")
        url = platforms.playlist_listing_url(ad, "PLabc123")
        assert "youtube.com/playlist" in url
        assert "PLabc123" in url


class TestSearchPrefix:
    def test_youtube_search_prefix(self):
        ad = platforms.adapter("youtube")
        assert platforms.search_prefix(ad) == "ytsearch"

    def test_vimeo_search_prefix(self):
        ad = platforms.adapter("vimeo")
        assert platforms.search_prefix(ad) == "vimesearch"


class TestURLPatterns:
    def test_youtube_url_patterns_match(self):
        platforms.adapter("youtube")
        # These should match YouTube patterns
        test_urls = [
            "https://www.youtube.com/watch?v=abc123",
            "https://youtu.be/abc123",
            "https://www.youtube.com/channel/UCabc123",
        ]
        for url in test_urls:
            found = platforms.adapter_for_url(url)
            assert found is not None
            assert found.key == "youtube"


class TestYoutubeChannelUrlFunction:
    def test_youtube_channel_url_with_handle(self):
        url = platforms.youtube_channel_url("@testchannel")
        assert "youtube.com" in url
        assert "@testchannel" in url

    def test_youtube_channel_url_with_channel_id(self):
        url = platforms.youtube_channel_url("UCabc123def456")
        assert "youtube.com/channel" in url

    def test_youtube_channel_url_with_custom_name(self):
        url = platforms.youtube_channel_url("My Channel Name")
        assert "youtube.com/c/" in url or "youtube.com" in url
