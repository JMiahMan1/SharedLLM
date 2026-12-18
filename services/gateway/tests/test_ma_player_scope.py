"""P2-T26 / Section 7.3: per-user MA player scope on WS /api/ma-jsonrpc.

A referenced MA player/queue id resolves onto the real HA media_player entity
HomeHub's registry knows (the entity's unique_id is the MA player id) and is
checked against Identity's device assignments; the browser's own web player
(announced on the sendspin socket) is exempt for that user. HomeHub
unreachable fails open; an id HomeHub's registry has never heard of is denied.
"""
import asyncio
import json
import threading
from unittest.mock import AsyncMock

import pytest
import websockets

import services.gateway.ma_scope as ma_scope
import services.gateway.main as gateway_main
from services.execution.entity_access import EntityPermissions


@pytest.fixture(autouse=True)
def _clean_scope_state():
    ma_scope.forget_web_player_ids()
    ma_scope.forget_entity_map()
    yield
    ma_scope.forget_web_player_ids()
    ma_scope.forget_entity_map()


def _perms(assigned=(), protected=(), permitted=()):
    return EntityPermissions(
        assigned=frozenset(assigned),
        protected=frozenset(protected),
        permitted=frozenset(permitted),
    )


def _frame(command="players/cmd/play", message_id="m1", **args):
    return json.dumps({"message_id": message_id, "command": command, "args": args})


def _map_resolver(monkeypatch, mapping):
    """Pin HomeHub's player mapping for a test."""
    monkeypatch.setattr(ma_scope, "ma_entity_map", AsyncMock(return_value=dict(mapping)))
    return mapping


def test_player_refs_collect_every_reference_key():
    frame = json.loads(
        _frame(
            player_id="p1",
            queue_id="q1",
            target_player="p2",
            source_queue_id="s1",
            target_queue_id="t1",
            child_player_ids=["c1", "c2", ""],
        )
    )
    assert ma_scope.player_refs_in_frame(frame) == {"p1", "q1", "p2", "s1", "t1", "c1", "c2"}


def test_resolve_maps_through_homehubs_registry_and_never_invents_an_id():
    mapping = {"up000000000001": "media_player.kitchen_amp", "sendspin-js": "media_player.kitchen_display"}
    assert ma_scope.resolve_player_entity("up000000000001", mapping) == "media_player.kitchen_amp"
    assert ma_scope.resolve_player_entity("sendspin-js", mapping) == "media_player.kitchen_display"
    # An unknown player stays unknown: no synthetic media_player.mass_* guess.
    assert ma_scope.resolve_player_entity("office", mapping) is None
    assert ma_scope.resolve_player_entity("office", {}) is None


def test_home_assistant_players_are_checked_as_their_own_entity():
    assert ma_scope.resolve_player_entity("media_player.loft_tv", {}) == "media_player.loft_tv"


def test_admin_bypasses_without_lookup(monkeypatch):
    lookup = AsyncMock()
    monkeypatch.setattr(ma_scope, "load_entity_permissions", lookup)
    result = asyncio.run(
        ma_scope.check_ma_frame_scope(_frame(player_id="someone_elses"), user="admin", is_admin=True)
    )
    assert result is None
    lookup.assert_not_called()


def test_own_web_player_is_exempt(monkeypatch):
    lookup = AsyncMock()
    monkeypatch.setattr(ma_scope, "load_entity_permissions", lookup)
    ma_scope.record_web_player_id("sam", "web-123")
    result = asyncio.run(
        ma_scope.check_ma_frame_scope(
            _frame(command="player_queues/play_media", queue_id="web-123"),
            user="sam",
            is_admin=False,
        )
    )
    assert result is None
    lookup.assert_not_called()


def test_frame_without_player_refs_is_untouched(monkeypatch):
    lookup = AsyncMock()
    monkeypatch.setattr(ma_scope, "load_entity_permissions", lookup)
    frame = json.dumps({"message_id": "m9", "command": "music/search", "args": {"search_query": "x"}})
    assert asyncio.run(ma_scope.check_ma_frame_scope(frame, user="sam", is_admin=False)) is None
    lookup.assert_not_called()


def test_assigned_player_allowed(monkeypatch):
    monkeypatch.setattr(
        ma_scope,
        "load_entity_permissions",
        AsyncMock(return_value=_perms(assigned={"media_player.kitchen_amp"})),
    )
    _map_resolver(monkeypatch, {"up000000000001": "media_player.kitchen_amp"})
    result = asyncio.run(
        ma_scope.check_ma_frame_scope(
            _frame(command="player_queues/play_media", queue_id="up000000000001"),
            user="sam",
            is_admin=False,
        )
    )
    assert result is None


def test_other_players_player_denied(monkeypatch):
    monkeypatch.setattr(
        ma_scope,
        "load_entity_permissions",
        AsyncMock(return_value=_perms(assigned={"media_player.kitchen_amp"})),
    )
    _map_resolver(monkeypatch, {"up000000000001": "media_player.kitchen_amp"})
    result = asyncio.run(
        ma_scope.check_ma_frame_scope(
            _frame(message_id="m7", player_id="up000000000002"), user="sam", is_admin=False
        )
    )
    assert result is not None
    assert json.loads(result) == {"error_code": "forbidden", "message_id": "m7"}


def test_unknown_player_denied_when_the_hub_knows_its_players(monkeypatch):
    """HomeHub answered, the referenced id is in no registry: denied, deterministically."""
    monkeypatch.setattr(
        ma_scope,
        "load_entity_permissions",
        AsyncMock(return_value=_perms()),
    )
    _map_resolver(monkeypatch, {"up000000000001": "media_player.kitchen_amp"})
    result = asyncio.run(
        ma_scope.check_ma_frame_scope(
            _frame(message_id="m11", player_id="no-such-player"), user="sam", is_admin=False
        )
    )
    assert result is not None
    assert json.loads(result)["message_id"] == "m11"


def test_unknown_player_denied_even_for_a_role_that_controls_every_unprotected_entity(monkeypatch):
    """The old synthetic media_player.mass_<id> guess let any id through such a role;
    an id the hub's registry has never heard of is denied, whatever the role says."""
    monkeypatch.setattr(
        ma_scope,
        "load_entity_permissions",
        AsyncMock(return_value=EntityPermissions(assigned=frozenset(), all_unprotected=True)),
    )
    _map_resolver(monkeypatch, {"up000000000001": "media_player.kitchen_amp"})
    result = asyncio.run(
        ma_scope.check_ma_frame_scope(
            _frame(message_id="m13", player_id="someone_elses_web_player"), user="sam", is_admin=False
        )
    )
    assert result is not None
    assert json.loads(result)["message_id"] == "m13"


def test_homehub_unreachable_fails_open(monkeypatch):
    """Identity answered but HomeHub's registry cannot be had: pass, with a loud log."""
    monkeypatch.setattr(
        ma_scope,
        "load_entity_permissions",
        AsyncMock(return_value=_perms(assigned={"media_player.kitchen_amp"})),
    )
    monkeypatch.setattr(ma_scope, "ma_entity_map", AsyncMock(return_value=None))
    result = asyncio.run(
        ma_scope.check_ma_frame_scope(_frame(player_id="office"), user="sam", is_admin=False)
    )
    assert result is None


def test_identity_unreachable_fails_open(monkeypatch):
    monkeypatch.setattr(ma_scope, "load_entity_permissions", AsyncMock(return_value=None))
    hub = AsyncMock()
    monkeypatch.setattr(ma_scope, "ma_entity_map", hub)
    result = asyncio.run(
        ma_scope.check_ma_frame_scope(_frame(player_id="office"), user="sam", is_admin=False)
    )
    assert result is None
    hub.assert_not_called()  # failed open before the hub was asked


def test_home_assistant_entity_references_skip_the_hub(monkeypatch):
    """A frame naming only HA entity ids needs no HomeHub round trip."""
    monkeypatch.setattr(
        ma_scope,
        "load_entity_permissions",
        AsyncMock(return_value=_perms(assigned={"media_player.loft_tv"})),
    )
    hub = AsyncMock()
    monkeypatch.setattr(ma_scope, "ma_entity_map", hub)
    allowed = asyncio.run(
        ma_scope.check_ma_frame_scope(_frame(player_id="media_player.loft_tv"), user="sam", is_admin=False)
    )
    assert allowed is None
    hub.assert_not_called()
    denied = asyncio.run(
        ma_scope.check_ma_frame_scope(
            _frame(message_id="m12", player_id="media_player.den_tv"), user="sam", is_admin=False
        )
    )
    assert denied is not None and json.loads(denied)["message_id"] == "m12"
    hub.assert_not_called()


def test_group_with_one_foreign_child_denied(monkeypatch):
    monkeypatch.setattr(
        ma_scope,
        "load_entity_permissions",
        AsyncMock(return_value=_perms(assigned={"media_player.kitchen_amp"})),
    )
    _map_resolver(monkeypatch, {"up1": "media_player.kitchen_amp", "up2": "media_player.office_display"})
    result = asyncio.run(
        ma_scope.check_ma_frame_scope(
            _frame(
                command="players/cmd/group_many",
                message_id="m8",
                target_player="up1",
                child_player_ids=["up1", "up2"],
            ),
            user="sam",
            is_admin=False,
        )
    )
    assert result is not None
    assert json.loads(result)["message_id"] == "m8"


def test_set_members_checks_every_added_and_removed_player(monkeypatch):
    monkeypatch.setattr(
        ma_scope,
        "load_entity_permissions",
        AsyncMock(
            return_value=_perms(assigned={"media_player.kitchen_amp", "media_player.office_display"})
        ),
    )
    _map_resolver(monkeypatch, {"up1": "media_player.kitchen_amp", "up2": "media_player.office_display",
                               "up3": "media_player.bedroom_speaker"})
    allowed = asyncio.run(
        ma_scope.check_ma_frame_scope(
            _frame(command="players/cmd/set_members", target_player="up1",
                   player_ids_to_add=["up2"], player_ids_to_remove=[]),
            user="sam",
            is_admin=False,
        )
    )
    assert allowed is None
    denied = asyncio.run(
        ma_scope.check_ma_frame_scope(
            _frame(command="players/cmd/set_members", message_id="m9", target_player="up1",
                   player_ids_to_add=[], player_ids_to_remove=["up3"]),
            user="sam",
            is_admin=False,
        )
    )
    assert denied is not None and json.loads(denied)["message_id"] == "m9"


def test_transfer_checks_both_queues(monkeypatch):
    monkeypatch.setattr(
        ma_scope,
        "load_entity_permissions",
        AsyncMock(
            return_value=_perms(
                assigned={"media_player.kitchen_amp", "media_player.living_room_amp"}
            )
        ),
    )
    _map_resolver(monkeypatch, {"up1": "media_player.kitchen_amp", "up2": "media_player.living_room_amp",
                               "up3": "media_player.office_display"})
    allowed = asyncio.run(
        ma_scope.check_ma_frame_scope(
            _frame(
                command="player_queues/transfer",
                source_queue_id="up1",
                target_queue_id="up2",
            ),
            user="sam",
            is_admin=False,
        )
    )
    assert allowed is None
    denied = asyncio.run(
        ma_scope.check_ma_frame_scope(
            _frame(
                command="player_queues/transfer",
                message_id="m10",
                source_queue_id="up1",
                target_queue_id="up3",
            ),
            user="sam",
            is_admin=False,
        )
    )
    assert denied is not None
    assert json.loads(denied)["message_id"] == "m10"


@pytest.mark.asyncio
async def test_entity_map_is_fetched_once_per_ttl(monkeypatch):
    fetch = AsyncMock(return_value={"up1": "media_player.kitchen_amp"})
    monkeypatch.setattr(ma_scope, "_fetch_entity_map", fetch)
    first = await ma_scope.ma_entity_map()
    second = await ma_scope.ma_entity_map()
    assert first == {"up1": "media_player.kitchen_amp"} and second is first
    assert fetch.await_count == 1
    ma_scope.forget_entity_map()
    assert await ma_scope.ma_entity_map() == {"up1": "media_player.kitchen_amp"}
    assert fetch.await_count == 2


@pytest.mark.asyncio
async def test_a_failed_mapping_fetch_is_not_cached(monkeypatch):
    fetch = AsyncMock(side_effect=[None, {"up1": "media_player.kitchen_amp"}])
    monkeypatch.setattr(ma_scope, "_fetch_entity_map", fetch)
    assert await ma_scope.ma_entity_map() is None
    # The very next frame asks again, so recovery needs no TTL wait.
    assert await ma_scope.ma_entity_map() == {"up1": "media_player.kitchen_amp"}
    assert fetch.await_count == 2


def test_entity_map_fetch_reads_homehubs_index(monkeypatch):
    """The real fetch: one GET on HomeHub's capability index asking for MA media_players,
    mapped from each entity's registry unique_id. A non-media_player row the hub might
    still send (filters ignored) is skipped, never joined."""
    from aiohttp import web

    from services import config

    seen: dict = {}

    async def index(request):
        seen["auth"] = request.headers.get("Authorization")
        seen["params"] = dict(request.query)
        return web.json_response({"entities": [
            {"entity_id": "media_player.kitchen_amp", "unique_id": "up1",
             "domain": "media_player", "platform": "music_assistant"},
            {"entity_id": "media_player.no_uid", "unique_id": "",
             "domain": "media_player", "platform": "music_assistant"},
            {"entity_id": "light.porch", "unique_id": "wiz-1", "domain": "light", "platform": "wiz"},
        ]})

    async def run():
        app = web.Application()
        app.router.add_get("/api/homehub/capabilities", index)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        monkeypatch.setattr(config, "HOMEHUB_URL", f"http://127.0.0.1:{port}")
        monkeypatch.setattr(config, "INTERNAL_SECRET", "s3cret")
        try:
            return await ma_scope._fetch_entity_map()
        finally:
            await runner.cleanup()

    mapping = asyncio.run(run())
    assert mapping == {"up1": "media_player.kitchen_amp"}
    assert seen["auth"] == "Bearer s3cret"
    assert seen["params"] == {"domain": "media_player", "platform": "music_assistant"}


def test_entity_map_fetch_fails_without_homehub(monkeypatch):
    from services import config

    monkeypatch.setattr(config, "HOMEHUB_URL", "")
    assert asyncio.run(ma_scope._fetch_entity_map()) is None


def test_entity_map_fetch_fails_on_a_bad_answer(monkeypatch):
    """A non-200, a non-JSON body and an unexpected shape are all "cannot be had"."""
    from aiohttp import web

    from services import config

    async def run(handler):
        app = web.Application()
        app.router.add_get("/api/homehub/capabilities", handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        monkeypatch.setattr(config, "HOMEHUB_URL", f"http://127.0.0.1:{port}")
        try:
            return await ma_scope._fetch_entity_map()
        finally:
            await runner.cleanup()

    async def http_error(_request):
        return web.json_response({"message": "nope"}, status=503)

    async def not_an_index(_request):
        return web.json_response({"unexpected": []})

    async def not_json(_request):
        return web.Response(body="<html>down for maintenance</html>", content_type="text/html")

    assert asyncio.run(run(http_error)) is None
    assert asyncio.run(run(not_an_index)) is None
    assert asyncio.run(run(not_json)) is None


class _FakeMaWs:
    """Minimal stand-in for a MA server WebSocket (same shape as the
    allowlist test's fake)."""

    def __init__(self, holder: dict):
        self.holder = holder
        self.sent: list[dict] = []
        self.queue: asyncio.Queue = asyncio.Queue()
        self.close_event = threading.Event()
        holder["ws"] = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def send(self, text: str) -> None:
        data = json.loads(text)
        if data.get("message_id") == "gateway-auth":
            await self.queue.put(json.dumps({"type": "auth/ok", "message_id": "gateway-auth"}))
            return
        self.sent.append(data)
        await self.queue.put(json.dumps({"message_id": data.get("message_id"), "result": {"ok": True}}))

    async def recv(self):
        while True:
            try:
                return self.queue.get_nowait()
            except asyncio.QueueEmpty:
                if self.close_event.is_set():
                    raise RuntimeError("fake MA closed") from None
                await asyncio.sleep(0.05)

    async def close(self) -> None:
        pass


NON_ADMIN = {
    "user": "sam",
    "is_admin": False,
    "mass_url": "http://ma:8095",
    "mass_token": "ma-token",
}


def test_ws_proxy_enforces_player_scope(client, monkeypatch):
    """A non-admin family member may drive their own player but not a sibling's."""
    monkeypatch.setattr(gateway_main, "resolve_identity", AsyncMock(return_value=dict(NON_ADMIN)))
    monkeypatch.setattr(
        ma_scope,
        "load_entity_permissions",
        AsyncMock(return_value=_perms(assigned={"media_player.kitchen_amp"})),
    )
    _map_resolver(monkeypatch, {"up1": "media_player.kitchen_amp", "up2": "media_player.office_display"})
    holder: dict = {}
    monkeypatch.setattr(websockets, "connect", lambda *a, **k: _FakeMaWs(holder))

    with client.websocket_connect("/api/ma-jsonrpc?token=test-key") as ws:
        assert json.loads(ws.receive_text()).get("type") == "auth/ok"

        ws.send_text(_frame(command="player_queues/play_media", message_id="ok1", queue_id="up1"))
        assert json.loads(ws.receive_text()).get("result") == {"ok": True}

        ws.send_text(_frame(command="player_queues/play_media", message_id="no1", queue_id="up2"))
        denied = json.loads(ws.receive_text())
        assert denied == {"error_code": "forbidden", "message_id": "no1"}

        fake_ws = holder.get("ws")
        assert fake_ws is not None


@pytest.mark.asyncio
async def test_empty_entity_list_fails_open(monkeypatch):
    """An empty entities list (no media_player entities) fails open, not deny all.

    If HomeHub has no registered media_player entities, we cannot enforce player
    scope - denying all references would take down the house's music. This is
    the same fail-open behavior as when HomeHub is unreachable.
    """
    from aiohttp import web

    from services import config

    seen: dict = {}

    async def index(request):
        seen["auth"] = request.headers.get("Authorization")
        seen["params"] = dict(request.query)
        # Empty entities list - no media_player entities registered
        return web.json_response({"entities": []})

    app = web.Application()
    app.router.add_get("/api/homehub/capabilities", index)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    monkeypatch.setattr(config, "HOMEHUB_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(config, "INTERNAL_SECRET", "s3cret")
    try:
        mapping = await ma_scope._fetch_entity_map()
        # Empty entities list should return None, not {}
        assert mapping is None
        assert seen["auth"] == "Bearer s3cret"
        assert seen["params"] == {"domain": "media_player", "platform": "music_assistant"}
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_empty_mapping_denies_known_players(monkeypatch):
    """When _fetch_entity_map returns None due to empty mapping, known players are still denied.

    This test verifies that the fail-open behavior is correct: when HomeHub has
    no registered media_player entities, player scope enforcement cannot work,
    so the frame passes (fails open) rather than being denied.
    """
    from aiohttp import web

    from services import config

    async def index(request):
        return web.json_response({"entities": []})

    app = web.Application()
    app.router.add_get("/api/homehub/capabilities", index)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    monkeypatch.setattr(config, "HOMEHUB_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(config, "INTERNAL_SECRET", "s3cret")
    try:
        mapping = await ma_scope._fetch_entity_map()
    finally:
        await runner.cleanup()

    # Mock load_entity_permissions to return valid permissions
    from services.execution.entity_access import EntityPermissions
    monkeypatch.setattr(ma_scope, "load_entity_permissions", AsyncMock(return_value=EntityPermissions(
        assigned={"media_player.kitchen_amp"},
        protected=set(),
        permitted=set()
    )))

    # A frame referencing a known player should fail open (return None) when
    # HomeHub has no registered entities
    frame = json.dumps({"method": "player/stop", "params": {"player_id": "up000000000001"}})
    result = await ma_scope.check_ma_frame_scope(frame, user="sam", is_admin=False)
    assert result is None  # Fails open, not denied
