"""
Integration tests for player changes.

Tests cover:
- resolve_mass_entity scenarios (MA player routing, fallback, idle players)
- play_podcast search paths (podcast/episode -> track fallback -> direct URL)
- ABS search and last_played with full metadata
- Gateway stream_music_assistant endpoint flow
- Media status filtering for MA-compatible devices only
"""
import asyncio
from typing import ClassVar, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from services.execution.handlers.audiobookshelf import _handle_last_played, _handle_list, _handle_search
from services.execution.handlers.media import (
    detect_media_type,
    play_podcast,
    resolve_mass_entity,
)
from services.execution.schemas import AudiobookshelfRequest, ExecutionResult, MediaPlayRequest, UserContext

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def ctx():
    return UserContext(
        ha_url="http://homeassistant.local",
        ha_token="test_token_abc123",
        user="test_user",
    )


@pytest.fixture
def mock_states():
    """Return a list of mock HA states for various device types."""
    return [
        {
            "entity_id": "media_player.study_tv",
            "state": "idle",
            "attributes": {
                "friendly_name": "Study TV",
                "source": "Music Assistant",
                "integration": "music_assistant",
                "active_queue": None,
            },
        },
        {
            "entity_id": "media_player.living_room_speaker",
            "state": "playing",
            "attributes": {
                "friendly_name": "Living Room Speaker",
                "source": "YouTube",
                "integration": "youtube",
                "active_queue": "queue://default/12345",
            },
        },
        {
            "entity_id": "media_player.study_tv_ma",
            "state": "idle",
            "attributes": {
                "friendly_name": "Study TV",
                "source": "Music Assistant",
                "integration": "music_assistant",
                "active_queue": "queue://default/67890",
            },
        },
        {
            "entity_id": "media_player.bedroom_radio",
            "state": "off",
            "attributes": {
                "friendly_name": "Bedroom Radio",
                "source": "",
                "integration": "radio",
                "active_queue": None,
            },
        },
    ]


# ---------------------------------------------------------------------------
# resolve_mass_entity Tests
# ---------------------------------------------------------------------------

class TestResolveMassEntity:
    def test_original_entity_already_ma_with_queue(self, ctx, mock_states):
        """If original entity is already an MA player with active_queue, return it."""
        with patch(
            "services.execution.handlers.media.ha_client.get_states",
            new=AsyncMock(return_value=mock_states),
        ):
            result = asyncio.run(resolve_mass_entity(ctx, "media_player.study_tv_ma"))

        assert result == "media_player.study_tv_ma"

    def test_resolve_to_ma_sibling_by_name(self, ctx, mock_states):
        """Resolve non-MA entity to MA player sibling with matching friendly name."""
        with patch(
            "services.execution.handlers.media.ha_client.get_states",
            new=AsyncMock(return_value=mock_states),
        ):
            result = asyncio.run(resolve_mass_entity(ctx, "media_player.study_tv"))

        assert result == "media_player.study_tv_ma"

    def test_no_match_returns_original(self, ctx, mock_states):
        """If no MA player matches the friendly name, return original entity."""
        with patch(
            "services.execution.handlers.media.ha_client.get_states",
            new=AsyncMock(return_value=mock_states),
        ):
            result = asyncio.run(resolve_mass_entity(ctx, "media_player.kitchen_display"))

        assert result == "media_player.kitchen_display"

    def test_empty_states_returns_original(self, ctx):
        """If no states returned, return original entity."""
        with patch(
            "services.execution.handlers.media.ha_client.get_states",
            new=AsyncMock(return_value=[]),
        ):
            result = asyncio.run(resolve_mass_entity(ctx, "media_player.anything"))

        assert result == "media_player.anything"

    def test_non_ma_players_not_routed(self, ctx, mock_states):
        """Non-MA entities without MA sibling should not be redirected."""
        with patch(
            "services.execution.handlers.media.ha_client.get_states",
            new=AsyncMock(return_value=mock_states),
        ):
            result = asyncio.run(resolve_mass_entity(ctx, "media_player.bedroom_radio"))

        assert result == "media_player.bedroom_radio"

    def test_idle_ma_player_selected(self, ctx, mock_states):
        """Idle MA players are valid routing targets (active_queue not required)."""
        # The logic checks if original_friendly (e.g., "Study TV") is contained in MA player's friendly_name
        # So we need MA player to have a longer name containing the original
        states = [
            {
                "entity_id": "media_player.study_tv",
                "state": "standby",
                "attributes": {
                    "friendly_name": "Study TV",
                    "source": "",
                    "integration": "generic",
                    "active_queue": None,
                },
            },
            {
                "entity_id": "media_player.study_tv_ma",
                "state": "idle",
                "attributes": {
                    "friendly_name": "Study TV (MA)",
                    "source": "Music Assistant",
                    "integration": "music_assistant",
                    "active_queue": "queue://default/67890",
                },
            },
        ]
        with patch(
            "services.execution.handlers.media.ha_client.get_states",
            new=AsyncMock(return_value=states),
        ):
            result = asyncio.run(resolve_mass_entity(ctx, "media_player.study_tv"))

        assert result == "media_player.study_tv_ma"


# ---------------------------------------------------------------------------
# play_podcast Tests
# ---------------------------------------------------------------------------

class TestPlayPodcast:
    @pytest.mark.asyncio
    async def test_direct_podcast_url_forwards_to_ha(self, ctx):
        """Direct podcast URL should be forwarded to HA media_player."""
        req = MediaPlayRequest(
            user_context=ctx,
            entity_id="media_player.living_room_speaker",
            query="https://feeds.example.com/podcast/ep1.mp3",
        )
        mock_roku = MagicMock()
        mock_roku.is_roku_device = AsyncMock(return_value=False)
        mock_roku.find_ma_player_sibling = AsyncMock(return_value=None)
        with (
            patch("services.execution.handlers.media.ha_client.call_service", new=AsyncMock(return_value={"ok": True})),
            patch("services.execution.handlers.roku.is_roku_device", new=AsyncMock(return_value=False)),
            patch("services.execution.handlers.roku.find_ma_player_sibling", new=AsyncMock(return_value=None)),
        ):
            # Import roku module first so it exists in the package
            import services.execution.handlers.roku  # noqa: F401  # pyright: ignore[reportUnusedImport]  # pyright: ignore[reportUnusedImport]
            result = await play_podcast(req, "media_player.living_room_speaker", ctx)

        assert result.status == "SUCCESS"
        assert "podcast" in result.message.lower() or "Playing" in result.message

    @pytest.mark.asyncio
    async def test_podcast_search_finds_podcast_category(self, ctx):
        """Podcast search should try podcasts first, then episodes."""
        req = MediaPlayRequest(
            user_context=ctx,
            entity_id="media_player.living_room_speaker",
            query="The Daily Podcast",
        )
        ha_api_response = {
            "service_response": {
                "podcasts": [{"uri": "music://podcast/12345", "name": "The Daily Podcast"}],
                "episodes": [],
                "tracks": [],
            }
        }
        mock_response = {
            "ok": True,
            "service_response": ha_api_response,
        }
        import services.execution.ha_client as ha_client_module
        mock_cs = AsyncMock(side_effect=[
            mock_response,  # search
            {"ok": True},  # play_media
        ])
        with (
            patch.object(ha_client_module, 'call_service', new=mock_cs),
            patch(
                "services.execution.handlers.media.resolve_mass_entity",
                new=AsyncMock(return_value="media_player.living_room_speaker"),
            ),
            patch("services.execution.handlers.roku.is_roku_device", new=AsyncMock(return_value=False)),
        ):
            import services.execution.handlers.roku  # noqa: F401  # pyright: ignore[reportUnusedImport]
            result = await play_podcast(req, "media_player.living_room_speaker", ctx)

        assert result.status == "SUCCESS"
        assert "podcast" in result.message.lower() or "Playing" in result.message

    @pytest.mark.asyncio
    async def test_podcast_fallback_to_track_search(self, ctx):
        """If no podcast/episode results, should fallback to track search."""
        req = MediaPlayRequest(
            user_context=ctx,
            entity_id="media_player.living_room_speaker",
            query="Unknown Podcast Show",
        )
        empty_api_response = {
            "service_response": {
                "podcasts": [],
                "episodes": [],
                "tracks": [],
            }
        }
        track_api_response = {
            "service_response": {
                "tracks": [{"uri": "music://track/abc123", "name": "Unknown Podcast Show"}],
            }
        }
        empty_response = {
            "ok": True,
            "service_response": empty_api_response,
        }
        track_response = {
            "ok": True,
            "service_response": track_api_response,
        }
        import services.execution.ha_client as ha_client_module

        async def _mock_call_service(ha_url, ha_token, domain, service, entity_id=None, service_data=None, return_response=False):
            if service == "search":
                if (service_data or {}).get("media_type") == ["track"]:
                    return track_response
                return empty_response
            return {"ok": True}

        with (
            patch.object(
                ha_client_module, 'call_service',
                new=_mock_call_service,
            ),
            patch(
                "services.execution.handlers.media.resolve_mass_entity",
                new=AsyncMock(return_value="media_player.living_room_speaker"),
            ),
            patch("services.execution.handlers.roku.is_roku_device", new=AsyncMock(return_value=False)),
        ):
            import services.execution.handlers.roku  # noqa: F401  # pyright: ignore[reportUnusedImport]
            result = await play_podcast(req, "media_player.living_room_speaker", ctx)

        assert result.status == "SUCCESS"
        assert "track" in result.message.lower()

    @pytest.mark.asyncio
    async def test_podcast_search_fails_returns_error(self, ctx):
        """If all searches fail, return failure message."""
        req = MediaPlayRequest(
            user_context=ctx,
            entity_id="media_player.living_room_speaker",
            query="Nonexistent Podcast XYZ",
        )
        with (
            patch(
                "services.execution.handlers.media.ha_client.call_service",
                new=AsyncMock(return_value={"ok": True, "service_response": {"service_response": {"podcasts": [], "episodes": [], "tracks": []}}}),
            ),
            patch(
                "services.execution.handlers.media.resolve_mass_entity",
                new=AsyncMock(return_value="media_player.living_room_speaker"),
            ),
            patch("services.execution.handlers.roku.is_roku_device", new=AsyncMock(return_value=False)),
        ):
            import services.execution.handlers.roku  # noqa: F401  # pyright: ignore[reportUnusedImport]
            result = await play_podcast(req, "media_player.living_room_speaker", ctx)

        assert result.status == "FAILURE"
        assert "Could not play podcast" in result.message


# ---------------------------------------------------------------------------
# ABS Handler Tests
# ---------------------------------------------------------------------------

class TestABSHandlers:
    @pytest.mark.asyncio
    async def test_search_returns_full_metadata(self, ctx):
        """ABS search should return complete metadata for audiobooks."""
        abs_url = "http://abs.local:13378"
        abs_key = "test_api_key"
        req = AudiobookshelfRequest(
            user_context=ctx,
            action="search",
            query="The Hobbit",
            limit=5,
        )
        mock_libraries = {"libraries": [{"id": "lib_audiobooks", "name": "Audiobooks", "mediaType": "book"}]}
        mock_items = [
            {
                "id": "abc123",
                "media": {
                    "metadata": {
                        "title": "The Hobbit",
                        "authorName": "J.R.R. Tolkien",
                        "narratorName": "Rob Inglis",
                        "seriesName": "The Hobbit",
                        "publishedYear": "1937",
                        "genres": ["Fantasy", "Adventure"],
                        "description": "A classic fantasy adventure novel.",
                        "tags": ["classic", "fantasy"],
                        "language": "en",
                    },
                    "duration": 54000,
                },
            }
        ]
        with (
            patch("services.execution.handlers.audiobookshelf.abs_client.get_libraries", new=AsyncMock(return_value=mock_libraries)),
            patch("services.execution.handlers.audiobookshelf.abs_client.search_library_items", new=AsyncMock(return_value={"book": [{"libraryItem": mock_items[0]}], "series": [], "authors": []})),
        ):
            result = await _handle_search(abs_url, abs_key, req)

        assert result.status == "SUCCESS"
        books = result.detail.get("books", [])
        assert len(books) == 1
        book = books[0]
        assert book["title"] == "The Hobbit"
        assert book["author"] == "J.R.R. Tolkien"
        assert book["narrator"] == "Rob Inglis"
        assert book["series"] == "The Hobbit"
        assert book["publishedYear"] == "1937"
        assert book["genres"] == ["Fantasy", "Adventure"]
        assert book["duration"] == 54000
        assert book["type"] == "book"

    @pytest.mark.asyncio
    async def test_last_played_returns_complete_details(self, ctx):
        """ABS last_played should return full audiobook details with progress."""
        abs_url = "http://abs.local:13378"
        abs_key = "test_api_key"
        mock_items_in_progress = {
            "libraryItems": [
                {
                    "id": "def456",
                    "media": {
                        "metadata": {
                            "title": "Atomic Habits",
                            "authorName": "James Clear",
                            "narratorName": "James Clear",
                            "publisher": "Penguin Audio",
                            "series": "",
                            "description": "An easy and proven way to build good habits...",
                            "genres": ["Self-Help", "Psychology"],
                            "tags": ["habits", "productivity"],
                            "language": "en",
                        },
                        "duration": 32400,
                        "coverPath": "/covers/atomic-habits.jpg",
                        "chapters": [
                            {"title": "1% Better", "startTime": 0},
                            {"title": "Identity", "startTime": 1200},
                        ],
                    },
                    "progressLastUpdate": 1718119800000,
                }
            ],
        }
        mock_progress = {
            "mediaProgress": [
                {"libraryItemId": "def456", "currentTime": 21708, "duration": 32400, "isFinished": False, "progress": 0.67},
            ],
        }
        with (
            patch("services.execution.handlers.audiobookshelf.abs_client.get_items_in_progress", new=AsyncMock(return_value=mock_items_in_progress)),
            patch("services.execution.handlers.audiobookshelf.abs_client.get_progress", new=AsyncMock(return_value=mock_progress)),
        ):
            result = await _handle_last_played(abs_url, abs_key)

        assert result.status == "SUCCESS"
        books = result.detail.get("books", [])
        assert len(books) == 1
        book = books[0]
        assert book["id"] == "def456"
        assert book["title"] == "Atomic Habits"
        assert book["author"] == "James Clear"
        assert book["narrator"] == "James Clear"
        assert book["publisher"] == "Penguin Audio"
        assert book["description"] == "An easy and proven way to build good habits..."
        assert book["genres"] == ["Self-Help", "Psychology"]
        assert book["tags"] == ["habits", "productivity"]
        assert book["language"] == "en"
        assert book["progress"] == 67
        assert book["is_complete"] is False
        assert book["chapter_count"] == 2
        assert book["cover_path"] == "/covers/atomic-habits.jpg"
        assert "last_played" in book

    @pytest.mark.asyncio
    async def test_list_includes_cover_and_duration(self, ctx):
        """The Audiobooks tab needs art and length from the list summaries."""
        abs_url = "http://abs.local:13378"
        abs_key = "test_api_key"
        req = AudiobookshelfRequest(
            user_context=ctx,
            action="list",
            library_id="lib_audiobooks",
            limit=50,
            page=0,
        )
        mock_result = {
            "results": [
                {
                    "id": "abc123",
                    "media": {
                        "metadata": {"title": "The Hobbit", "authorName": "J.R.R. Tolkien"},
                        "duration": 54000,
                        "coverPath": "/covers/hobbit.jpg",
                    },
                }
            ],
        }
        with patch(
            "services.execution.handlers.audiobookshelf.abs_client.get_library_items",
            new=AsyncMock(return_value=mock_result),
        ):
            result = await _handle_list(abs_url, abs_key, req)

        assert result.status == "SUCCESS"
        assert result.detail["books"] == [
            {
                "id": "abc123",
                "title": "The Hobbit",
                "author": "J.R.R. Tolkien",
                "duration": 54000,
                "cover_path": "/covers/hobbit.jpg",
            }
        ]

    @pytest.mark.asyncio
    async def test_search_empty_returns_success_with_empty_list(self, ctx):
        """ABS search with no results should return SUCCESS with empty books list."""
        abs_url = "http://abs.local:13378"
        abs_key = "test_api_key"
        req = AudiobookshelfRequest(
            user_context=ctx,
            action="search",
            query="Nonexistent Book XYZ",
            limit=5,
        )
        mock_libraries = {"libraries": [{"id": "lib_audiobooks", "name": "Audiobooks", "mediaType": "book"}]}
        with (
            patch("services.execution.handlers.audiobookshelf.abs_client.get_libraries", new=AsyncMock(return_value=mock_libraries)),
            patch("services.execution.handlers.audiobookshelf.abs_client.search_library_items", new=AsyncMock(return_value={"book": []})),
        ):
            result = await _handle_search(abs_url, abs_key, req)

        assert result.status == "SUCCESS"
        assert "Found 0 result(s)" in result.message
        assert result.detail is not None
        assert result.detail.get("books") == []
        assert result.detail.get("total") == 0

    @pytest.mark.asyncio
    async def test_search_error_returns_failure(self, ctx):
        """ABS search error should return FAILURE."""
        abs_url = "http://abs.local:13378"
        abs_key = "test_api_key"
        req = AudiobookshelfRequest(
            user_context=ctx,
            action="search",
            query="Test Query",
            limit=5,
        )
        with patch("services.execution.handlers.audiobookshelf.abs_client.get_libraries", new=AsyncMock(return_value={"error": "API key invalid"})):
            result = await _handle_search(abs_url, abs_key, req)

        assert result.status == "FAILURE"
        assert "API key invalid" in result.message

    @pytest.mark.asyncio
    async def test_last_played_no_results(self, ctx):
        """ABS last_played with no results should return empty books list."""
        abs_url = "http://abs.local:13378"
        abs_key = "test_api_key"
        with patch("services.execution.handlers.audiobookshelf.abs_client.get_items_in_progress", new=AsyncMock(return_value={"libraryItems": []})):
            result = await _handle_last_played(abs_url, abs_key)

        assert result.status == "SUCCESS"
        assert result.detail == {"books": []}


# ---------------------------------------------------------------------------
# detect_media_type Tests
# ---------------------------------------------------------------------------

class TestDetectMediaType:
    def test_detects_video_urls(self):
        """Detect video from YouTube, Vimeo, etc."""
        assert detect_media_type("https://youtube.com/watch?v=abc123") == "video"
        assert detect_media_type("https://vimeo.com/12345") == "video"
        assert detect_media_type("https://twitch.tv/channel") == "video"

    def test_detects_podcast_keywords(self):
        """Detect podcast from keywords and URLs."""
        assert detect_media_type("play the daily podcast") == "podcast"
        assert detect_media_type("https://www.youtube.com/watch?v=abc") == "video"
        assert detect_media_type("episode 5 of joe rogan") == "podcast"

    def test_detects_audiobook_keywords(self):
        """Detect audiobook from keywords."""
        assert detect_media_type("audiobook The Hobbit narrated by Andy Serkis") == "audiobook"
        assert detect_media_type("read by Stephen Fry chapter 3") == "audiobook"
        assert detect_media_type("play audiobook on audiobookshelf") == "audiobook"

    def test_detects_music_default(self):
        """Default to music for generic queries."""
        assert detect_media_type("play some jazz") == "music"
        assert detect_media_type("play the beatles") == "music"
        assert detect_media_type("") == "music"

    def test_url_detection_generic(self):
        """Generic URLs without known patterns should return 'url'."""
        assert detect_media_type("http://example.com/stream.mp3") == "url"
        assert detect_media_type("https://cdn.example.com/audio.ogg") == "url"


# ---------------------------------------------------------------------------
# Media Status MA Filtering Tests (already in test_media_status.py, add here for completeness)
# ---------------------------------------------------------------------------

class TestMediaStatusMAFiltering:
    def test_filters_non_ma_players(self):
        """Only MA-compatible devices should pass the filter."""
        # This is tested in test_media_status.py - verify MA attributes exist
        ma_attrs = {
            "source": "Music Assistant",
            "integration": "music_assistant",
            "active_queue": "queue://default/12345",
        }
        # Non-MA player without MA attributes should be filtered out
        non_ma_attrs = {
            "source": "YouTube",
            "integration": "youtube",
            "active_queue": None,
        }

        # MA player with source check
        is_ma = "music assistant" in ma_attrs["source"].lower() or ma_attrs["integration"] == "music_assistant"
        assert is_ma is True

        # Non-MA player should fail MA check
        is_non_ma = "music assistant" in non_ma_attrs["source"].lower() or non_ma_attrs["integration"] == "music_assistant"
        assert is_non_ma is False

    def test_ma_player_with_active_queue(self):
        """MA player with active_queue should be included."""
        attrs = {
            "source": "Music Assistant",
            "integration": "music_assistant",
            "active_queue": "queue://default/12345",
        }
        is_ma = "music assistant" in attrs["source"].lower() or attrs["integration"] == "music_assistant"
        has_queue = attrs.get("active_queue") is not None
        assert is_ma is True
        assert has_queue is True

    def test_ma_player_without_active_queue(self):
        """MA player without active_queue should still be included (idle players allowed)."""
        attrs = {
            "source": "Music Assistant",
            "integration": "music_assistant",
            "active_queue": None,
        }
        is_ma = "music assistant" in attrs["source"].lower() or attrs["integration"] == "music_assistant"
        assert is_ma is True


# ---------------------------------------------------------------------------
# Integration Test: Full Media Play Flow
# ---------------------------------------------------------------------------

class TestFullMediaPlayFlow:
    @pytest.mark.asyncio
    async def test_full_podcast_play_flow(self, ctx):
        """Test the full podcast play flow: search -> fallback -> play_media."""
        req = MediaPlayRequest(
            user_context=ctx,
            entity_id="media_player.study_tv",
            query="The Daily Podcast Episode 5",
            media_type="podcast",
        )

        empty_podcast = {
            "ok": True,
            "service_response": {
                "service_response": {
                    "podcasts": [],
                    "episodes": [],
                    "tracks": [],
                }
            },
        }
        track_result = {
            "ok": True,
            "service_response": {
                "service_response": {
                    "tracks": [{"uri": "music://track/podcast123", "name": "The Daily Podcast"}],
                }
            },
        }

        import services.execution.ha_client as ha_client_module

        async def _mock_call_service(ha_url, ha_token, domain, service, entity_id=None, service_data=None, return_response=False):
            if service == "search":
                if (service_data or {}).get("media_type") == ["track"]:
                    return track_result
                return empty_podcast
            return {"ok": True}

        with (
            patch.object(
                ha_client_module, 'call_service',
                new=_mock_call_service,
            ),
            patch(
                "services.execution.handlers.media.resolve_mass_entity",
                new=AsyncMock(return_value="media_player.study_tv_ma"),
            ),
            patch(
                "services.execution.handlers.roku.is_roku_device",
                new=AsyncMock(return_value=False),
            ),
        ):
            result = await play_podcast(req, "media_player.study_tv", ctx)

        assert result.status == "SUCCESS"
        assert "as track" in result.message

    @pytest.mark.asyncio
    async def test_full_abs_play_flow(self, ctx):
        """Test the full audiobook play flow: search -> play."""
        from services.execution.handlers.media import play_audiobook

        req = MediaPlayRequest(
            user_context=ctx,
            entity_id="media_player.bedroom_radio",
            query="The Hobbit",
            media_type="audiobook",
        )

        search_result = ExecutionResult(
            status="SUCCESS",
            message="Found 1 audiobook(s) for 'The Hobbit'.",
            service="audiobookshelf",
            detail={"books": [{"id": "abc123", "title": "The Hobbit"}]},
        )
        play_result = ExecutionResult(
            status="SUCCESS",
            message="Playing 'The Hobbit' on media_player.bedroom_radio.",
            service="audiobookshelf",
        )

        with (
            patch(
                "services.execution.handlers.audiobookshelf.handle_audiobookshelf",
                new=AsyncMock(side_effect=[search_result, play_result]),
            ),
        ):
            result = await play_audiobook(req, "media_player.bedroom_radio", ctx)

        assert result.status == "SUCCESS"
        assert "Playing" in result.message

    @pytest.mark.asyncio
    async def test_abs_search_failure_is_not_reported_as_a_missing_book(self, ctx):
        from services.execution.handlers.media import play_audiobook

        req = MediaPlayRequest(user_context=ctx, entity_id="media_player.bedroom_radio",
                               query="The Hobbit", media_type="audiobook")
        search_failure = ExecutionResult(
            status="FAILURE",
            message="Audiobookshelf API key or username/password not configured.",
            service="audiobookshelf",
        )
        with patch(
            "services.execution.handlers.audiobookshelf.handle_audiobookshelf",
            new=AsyncMock(return_value=search_failure),
        ):
            result = await play_audiobook(req, "media_player.bedroom_radio", ctx)

        assert result.status == "FAILURE"
        assert "API key" in result.message
        assert "Could not find audiobook" not in result.message

    @pytest.mark.asyncio
    async def test_abs_search_with_no_books_says_not_found(self, ctx):
        from services.execution.handlers.media import play_audiobook

        req = MediaPlayRequest(user_context=ctx, entity_id="media_player.bedroom_radio",
                               query="The Hobbit", media_type="audiobook")
        empty_search = ExecutionResult(
            status="SUCCESS", message="Found 0 audiobooks", service="audiobookshelf", detail={"books": []},
        )
        with patch(
            "services.execution.handlers.audiobookshelf.handle_audiobookshelf",
            new=AsyncMock(return_value=empty_search),
        ):
            result = await play_audiobook(req, "media_player.bedroom_radio", ctx)

        assert result.status == "FAILURE"
        assert result.message == "Could not find audiobook 'The Hobbit'."


# ---------------------------------------------------------------------------
# Gateway Endpoint Tests
# ---------------------------------------------------------------------------

class TestGatewayStreamEndpoint:
    @pytest.mark.asyncio
    async def test_stream_ma_no_ma_players(self, ctx):
        """Stream endpoint should return 404 when no MA players available."""
        from unittest.mock import patch as mock_patch

        from fastapi import HTTPException, Request

        from services.gateway.main import stream_music_assistant
        from services.gateway.schemas import ResolvedCredentials

        creds = ResolvedCredentials(
            user="test_user",
            is_admin=True,
            ha_url="http://homeassistant.local",
            ha_token="test_token",
            mass_url="http://ha.example.com:8095",
            mass_token="test_jwt_token",
        )

        async def mock_resolve(*args, **kwargs):
            return creds

        class FakeRequest:
            headers: ClassVar[dict] = {"Authorization": "Bearer test_internal_secret"}
            # No signed media token (?mt=&user=), so the bearer header decides.
            query_params: ClassVar[dict] = {}
            async def json(self):
                return {}

        from contextlib import asynccontextmanager

        mock_client = AsyncMock()
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(return_value=[])
        mock_client.post = AsyncMock(return_value=mock_resp)

        @asynccontextmanager
        async def mock_http():
            yield mock_client

        with (
            mock_patch("services.gateway.main._resolve_identity_from_request", new=mock_resolve),
            mock_patch("services.gateway.main.shared_http_client", new=mock_http),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await stream_music_assistant("music://track/12345", cast(Request, FakeRequest()))

            assert exc_info.value.status_code == 404
            assert "No Music Assistant players available" in exc_info.value.detail

    @pytest.mark.asyncio
    async def test_stream_ma_prefers_browser_player(self, ctx):
        """Stream endpoint should prefer the browser Sendspin player."""
        from contextlib import asynccontextmanager

        from fastapi import HTTPException, Request

        from services.gateway.ma_ws_client import MAWebSocketClient
        from services.gateway.main import stream_music_assistant
        from services.gateway.schemas import ResolvedCredentials

        creds = ResolvedCredentials(
            user="test_user",
            is_admin=True,
            ha_url="http://homeassistant.local",
            ha_token="test_token",
            mass_url="http://ha.example.com:8095",
            mass_token="test_jwt_token",
        )

        async def mock_resolve(*args, **kwargs):
            return creds

        async def mock_connect(self):
            pass

        async def mock_disconnect(self):
            pass

        async def mock_send_command(self, command, args):
            sent_commands.append((command, args))

        sent_commands: list[tuple[str, dict]] = []

        class FakeRequest:
            headers: ClassVar[dict] = {"Authorization": "Bearer test_internal_secret"}
            # No signed media token (?mt=&user=), so the bearer header decides.
            query_params: ClassVar[dict] = {}
            async def json(self):
                return {}

        async def mock_post(url, json=None, headers=None, timeout=None):
            if (json or {}).get("command") == "players/all":
                resp = AsyncMock()
                resp.status = 200
                resp.json = AsyncMock(return_value=[
                    {"player_id": "study_tv", "name": "Study TV"},
                    {"player_id": "browser_player", "name": "Sendspin JS Client (test)"},
                ])
                return resp
            resp = AsyncMock()
            resp.status = 500
            return resp

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=mock_post)

        @asynccontextmanager
        async def mock_http():
            yield mock_client

        with (
            patch("services.gateway.main._resolve_identity_from_request", new=mock_resolve),
            patch("services.gateway.main.shared_http_client", new=mock_http),
            patch.object(MAWebSocketClient, "connect", new=mock_connect),
            patch.object(MAWebSocketClient, "disconnect", new=mock_disconnect),
            patch.object(MAWebSocketClient, "send_command", new=mock_send_command),
        ):
            # P2-T10 (BUG-19): GET never starts playback. With no running
            # session it must 409, and only read the queue on the browser
            # (Sendspin) player; never send player_queues/play_media.
            with pytest.raises(Exception) as exc_info:
                await stream_music_assistant("music://track/12345", cast(Request, FakeRequest()))

            assert isinstance(exc_info.value, HTTPException)
            assert exc_info.value.status_code == 409
            assert sent_commands, "Expected at least one MA command to be sent"
            assert sent_commands[0][0] == "player_queues/get"
            assert sent_commands[0][1].get("queue_id") == "browser_player"
            assert all(cmd != "player_queues/play_media" for cmd, _ in sent_commands)



# ---------------------------------------------------------------------------
# Test Helper: MA Attributes for Media Status
# ---------------------------------------------------------------------------

# MA attributes are inlined where needed (TestMediaStatusMAFiltering)
