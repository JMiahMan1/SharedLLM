"""Workspace reads count as sources, but only for the lines they displayed."""

from __future__ import annotations

from pathlib import Path

import pytest

from services.gateway import agent_loop, citations
from services.gateway.workspace_read_sources import parse_read_command

_FIXTURE = Path(__file__).parent / "fixtures" / "v19_bonsai_report.md"
_AIOHTTP = "/usr/local/lib/python3.11/site-packages/aiohttp/web_ws.py"


def _numbered(start: int, lines: dict[int, str], through: int) -> str:
    return "\n".join(
        f"{number:>6}| {lines.get(number, f'filler text for line {number}')}"
        for number in range(start, through + 1)
    ) + "\n"


def _raw(start: int, lines: dict[int, str], through: int) -> str:
    return "\n".join(
        lines.get(number, f"filler text for line {number}")
        for number in range(start, through + 1)
    ) + "\n"


def _history() -> list[tuple[dict, dict]]:
    """The recorded reads behind the v19 Bonsai report fixture."""

    connection_46 = {
        46: "from aiohttp import ClientWebSocketResponse, WSMessage, WSMsgType, web",
    }
    connection_394 = {
        394: "self._wsock_server = web.WebSocketResponse(heartbeat=30, compress=False)",
    }
    websocket_early = {
        131: "        self._pong_heartbeat = heartbeat / 2.0",
    }
    websocket_late = {
        217: "        timeout = calculate_timeout_when(now, self._pong_heartbeat, timeout_ceil_threshold)",
        250: '            f"No PONG received after {self._pong_heartbeat} seconds"',
    }
    player_availability = {
        47: "    @property",
        48: "    def available(self) -> bool:",
        49: '        """Return if the player is currently available."""',
        50: "        return any(",
        51: "            (p := self.mass.players.get_player(pid)) and p.available_for_playback",
        52: "            for pid in self._backing_protocol_player_ids()",
        53: "        )",
        56: "    @property",
        57: "    def needs_setup(self) -> bool:",
        58: "        return any(p.connected and not p.set_up for p in self.backing_players)",
    }
    provider_init = {
        480: "        self.server_api = SendspinServer(",
        481: "            self.mass.loop,",
        482: "            identity,",
        483: "            self.mass.webserver.server_name,",
        484: "            self.mass.http_session,",
        485: "            pairing_store=pairing_store,",
        486: "            allow_unencrypted=allow_legacy_clients,",
        487: "            allow_noncompliant_clients=allow_legacy_clients,",
        488: "            languages=self._spoken_pin_languages(),",
        489: "        )",
    }
    spec_line = (
        "WebSocket control frames (Ping, Pong, Close; RFC 6455) are not Sendspin "
        "messages: they remain valid at any time, are not encrypted at the Noise "
        "layer, and Ping/Pong is the expected connection-liveness mechanism."
    )

    return [
        (
            {
                "action": "workspacefilereadrequest",
                "payload": {
                    "file_path": "ma-server/aiosendspin/aiosendspin/server/connection.py",
                    "offset_lines": 40,
                    "limit_lines": 10,
                },
            },
            {
                "status": "SUCCESS",
                "detail": {
                    "content": _numbered(40, connection_46, 49),
                    "path": "ma-server/aiosendspin/aiosendspin/server/connection.py",
                    "start_line": 40,
                    "total_lines": 500,
                },
            },
        ),
        (
            {
                "action": "workspaceshellrequest",
                "payload": {"command": "sed -n '390,398p' ma-server/aiosendspin/aiosendspin/server/connection.py"},
            },
            {
                "status": "SUCCESS",
                "detail": {
                    "command": "sed -n '390,398p' ma-server/aiosendspin/aiosendspin/server/connection.py",
                    "stdout": _raw(390, connection_394, 398),
                    "returncode": 0,
                },
            },
        ),
        (
            {
                "action": "workspaceshellrequest",
                "payload": {"command": f"sed -n '125,135p' {_AIOHTTP}"},
            },
            {
                "status": "SUCCESS",
                "detail": {
                    "command": f"sed -n '125,135p' {_AIOHTTP}",
                    "stdout": _raw(125, websocket_early, 135),
                    "returncode": 0,
                },
            },
        ),
        (
            {
                "action": "workspaceshellrequest",
                "payload": {"command": f"sed -n '200,300p' {_AIOHTTP}"},
            },
            {
                "status": "SUCCESS",
                "detail": {
                    "command": f"sed -n '200,300p' {_AIOHTTP}",
                    "stdout": _raw(200, websocket_late, 300),
                    "returncode": 0,
                },
            },
        ),
        (
            {
                "action": "workspaceshellrequest",
                "payload": {"command": 'rg -n "Ping/Pong" sendspin-spec/messaging.md'},
            },
            {
                "status": "SUCCESS",
                "detail": {
                    "command": 'rg -n "Ping/Pong" sendspin-spec/messaging.md',
                    "stdout": f"sendspin-spec/messaging.md:42:{spec_line}\n",
                    "returncode": 0,
                    "cwd": "/workspace",
                },
            },
        ),
        (
            {
                "action": "workspaceshellrequest",
                "payload": {
                    "command": "sed -n '45,60p' ma-server/music_assistant/models/protocol_backed_player.py"
                },
            },
            {
                "status": "SUCCESS",
                "detail": {
                    "command": "sed -n '45,60p' ma-server/music_assistant/models/protocol_backed_player.py",
                    "stdout": _raw(45, player_availability, 60),
                    "returncode": 0,
                },
            },
        ),
        (
            {
                "action": "workspaceshellrequest",
                "payload": {
                    "command": "sed -n '475,492p' ma-server/music_assistant/providers/sendspin/provider.py"
                },
            },
            {
                "status": "SUCCESS",
                "detail": {
                    "command": "sed -n '475,492p' ma-server/music_assistant/providers/sendspin/provider.py",
                    "stdout": _raw(475, provider_init, 492),
                    "returncode": 0,
                },
            },
        ),
        (
            {
                "action": "workspaceshellrequest",
                "payload": {
                    "command": "sed -n '135,145p' ma-server/music_assistant/providers/universal_player/player.py"
                },
            },
            {
                "status": "SUCCESS",
                "detail": {
                    "command": "sed -n '135,145p' ma-server/music_assistant/providers/universal_player/player.py",
                    "stdout": _raw(135, {}, 145),
                    "returncode": 0,
                },
            },
        ),
        (
            {
                "action": "workspaceshellrequest",
                "payload": {"command": "head -n 12 ma-server/requirements_all.txt"},
            },
            {
                "status": "SUCCESS",
                "detail": {
                    "command": "head -n 12 ma-server/requirements_all.txt",
                    "stdout": _raw(1, {9: "aiohttp==3.14.3"}, 12),
                    "returncode": 0,
                },
            },
        ),
    ]


def _recorded_sources() -> dict[str, str]:
    sources: dict[str, str] = {}
    for call, result in _history():
        action = call["action"]
        assert action in ("workspacefilereadrequest", "workspaceshellrequest")
        agent_loop.record_workspace_read_sources(
            result, action, call["payload"], sources
        )
    return sources


def _kinds(report: str, sources: dict[str, str]) -> list[str]:
    return [problem.kind for problem in citations.verify_citations(
        report, sources, require_citations=True
    )]


def test_v19_bonsai_report_line_citations_backed_by_workspace_reads_verify():
    report = _FIXTURE.read_text(encoding="utf-8")
    sources = _recorded_sources()
    problems = citations.verify_citations(report, sources, require_citations=True)
    messages = [problem.message for problem in problems]

    assert not any("aiohttp/web_ws.py:131" in message for message in messages)
    assert not any("aiohttp/web_ws.py" in message for message in messages)
    assert not any("sendspin-spec/messaging.md" in message for message in messages)
    assert not any("protocol_backed_player.py:47-53" in message for message in messages)
    assert not any("connection.py:394" in message for message in messages)
    assert not any("requirements_all.txt:9" in message for message in messages)
    assert citations._source_file_suffix(sources, "aiohttp/web_ws.py") is not None
    assert citations._source_file_suffix(sources, "sendspin-spec/messaging.md") is not None


def test_v19_line_outside_every_shown_range_stays_unverified():
    report = _FIXTURE.read_text(encoding="utf-8") + (
        "\n- A line not shown by any read: `aiohttp/web_ws.py:180`.\n"
        "- A line past the last read: `aiohttp/web_ws.py:301`.\n"
    )
    problems = citations.verify_citations(
        report, _recorded_sources(), require_citations=True
    )

    unseen = [p.message for p in problems if p.kind == "unseen_line_source"]
    assert any("aiohttp/web_ws.py:180" in message for message in unseen)
    assert any("L180" in message for message in unseen)
    assert any(
        problem.kind == "line_range" and "aiohttp/web_ws.py:301" in problem.message
        for problem in problems
    )


def test_v19_path_never_read_is_still_unfetched():
    report = _FIXTURE.read_text(encoding="utf-8") + (
        "\n- A path never read: `go/net/http/server.go` at `go/net/http/server.go:42`.\n"
    )
    problems = citations.verify_citations(
        report, _recorded_sources(), require_citations=True
    )

    assert any(
        p.kind == "unfetched_line_source" and "go/net/http/server.go:42" in p.message
        for p in problems
    )
    assert any(
        p.kind == "unfetched_file_path" and p.message == "Unfetched file path: go/net/http/server.go"
        for p in problems
    )


def test_v19_site_packages_read_is_resolved_by_path_suffix():
    sources = _recorded_sources()
    key = citations.normalize_url(_AIOHTTP)
    assert key in sources
    assert citations._source_file_suffix(sources, "aiohttp/web_ws.py") is not None
    assert citations.unseen_lines(sources[key], 131, 131) == []
    assert citations.unseen_lines(sources[key], 180, 180) == [180]

    quoted = citations.quote_source(sources, "aiohttp/web_ws.py", start_line=131, end_line=131)
    assert quoted["status"] == "SUCCESS"
    assert "self._pong_heartbeat = heartbeat / 2.0" in quoted["content"]

    refused = citations.quote_source(sources, "aiohttp/web_ws.py", start_line=180, end_line=180)
    assert refused["status"] == "ERROR"
    assert "were not shown" in refused["message"]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (
            "sed -n '460,520p' file.txt",
            ("sed", 460, 520),
        ),
        ("sed -n 46p file.txt", ("sed", 46, 46)),
    ],
)
def test_v19_sed_ranges_are_parsed(command, expected):
    specs = parse_read_command(command)
    assert len(specs) == 1
    assert (specs[0].kind, specs[0].start, specs[0].end) == expected


def test_v19_head_tail_and_cat_commands_are_parsed():
    head = parse_read_command("head -n 20 notes.md")[0]
    tail = parse_read_command("tail -n 15 notes.md")[0]
    cat = parse_read_command("cat -n notes.md")[0]
    plain = parse_read_command("cat notes.md")[0]
    numbered = parse_read_command("nl notes.md")[0]

    assert (head.kind, head.count) == ("head", 20)
    assert (tail.kind, tail.count) == ("tail", 15)
    assert cat.numbered is True
    assert plain.numbered is False
    assert numbered.numbered is True


@pytest.mark.parametrize("binary", ["rg", "grep"])
def test_v19_grep_hit_output_records_each_printed_line(binary):
    sources: dict[str, str] = {}
    result = {
        "status": "SUCCESS",
        "detail": {
            "command": f"{binary} -n 'needle' src/service.py",
            "stdout": "src/service.py:12:needle one\nsrc/service.py:40:needle two\n",
            "returncode": 0,
            "cwd": "/workspace",
        },
    }
    agent_loop.record_workspace_read_sources(
        result, "workspaceshellrequest", {"command": result["detail"]["command"]}, sources
    )

    key = citations.normalize_url("/workspace/src/service.py")
    assert citations.unseen_lines(sources[key], 12, 12) == []
    assert citations.unseen_lines(sources[key], 40, 40) == []
    assert citations.unseen_lines(sources[key], 13, 39) == list(range(13, 40))


def test_v19_cat_numbered_output_records_its_printed_numbers():
    sources: dict[str, str] = {}
    result = {
        "status": "SUCCESS",
        "detail": {
            "command": "cat -n src/service.py",
            "stdout": "     3| first shown line\n     9| second shown line\n",
            "returncode": 0,
            "cwd": "/workspace",
        },
    }
    agent_loop.record_workspace_read_sources(
        result, "workspaceshellrequest", {"command": "cat -n src/service.py"}, sources
    )

    key = citations.normalize_url("/workspace/src/service.py")
    assert citations.unseen_lines(sources[key], 3, 3) == []
    assert citations.unseen_lines(sources[key], 9, 9) == []
    assert citations.unseen_lines(sources[key], 5, 5) == [5]


@pytest.mark.parametrize(
    "command",
    [
        "find . -name '*.py'",
        "sed -n '1,10p' file.txt | head -n 3",
        "sed -n '1,10p' file.txt > copy.txt",
        "rg -n 'needle'",
        "python -c 'print(1)'",
        "sed -n 'not a range' file.txt",
    ],
)
def test_v19_unparseable_commands_record_nothing(command):
    sources: dict[str, str] = {}
    result = {
        "status": "SUCCESS",
        "detail": {"command": command, "stdout": "anything\n", "returncode": 0},
    }
    agent_loop.record_workspace_read_sources(
        result, "workspaceshellrequest", {"command": command}, sources
    )
    assert sources == {}


def test_v19_repeated_reads_accumulate_seen_lines():
    sources: dict[str, str] = {}
    first = {
        "status": "SUCCESS",
        "detail": {
            "command": "sed -n '10,12p' src/service.py",
            "stdout": "alpha\nbeta\ngamma\n",
            "returncode": 0,
            "cwd": "/workspace",
        },
    }
    second = {
        "status": "SUCCESS",
        "detail": {
            "command": "sed -n '40,41p' src/service.py",
            "stdout": "delta\nepsilon\n",
            "returncode": 0,
            "cwd": "/workspace",
        },
    }
    for result in (first, second):
        agent_loop.record_workspace_read_sources(
            result, "workspaceshellrequest", {"command": result["detail"]["command"]}, sources
        )

    key = citations.normalize_url("/workspace/src/service.py")
    assert citations.unseen_lines(sources[key], 10, 12) == []
    assert citations.unseen_lines(sources[key], 40, 41) == []
    assert citations.unseen_lines(sources[key], 13, 39) == list(range(13, 40))
