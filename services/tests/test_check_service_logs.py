"""scripts/check_service_logs.py: faults are found, counted together, and nothing private is printed."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("check_service_logs", ROOT / "scripts" / "check_service_logs.py")
logs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(logs)


def test_the_same_fault_counts_once_with_its_number():
    text = "\n".join(
        f'INFO:     10.0.0.{n}:4{n} - "POST /internal/users/alice/purge HTTP/1.1" 500 Internal Server Error' for n in (1, 2)
    )
    assert list(logs.group(text).values()) == [2]


def test_a_refused_notice_is_an_error_and_an_ordinary_line_is_not():
    refused = 'INFO:     10.0.0.1:5 - "POST /api/telemetry/notify HTTP/1.1" 422 Unprocessable Entity'
    assert logs.level(refused) == "error"
    assert logs.level('INFO:     10.0.0.1:5 - "GET /health HTTP/1.1" 200 OK') is None
    assert logs.level('INFO:     10.0.0.1:5 - "GET /missing HTTP/1.1" 404 Not Found') is None


def test_json_lines_use_their_level():
    assert logs.level(json.dumps({"level": "WARNING", "message": "x"})) == "warning"
    assert logs.level(json.dumps({"level": "INFO", "message": "no ERROR here"})) is None


def test_the_status_code_stays_readable():
    assert logs.normal("Notice nudge to alice failed: HTTP 422").endswith("HTTP 422")


def test_keys_and_queries_are_not_printed():
    line = logs.normal("ERROR GET /a?key=abc123 token=hunter2secret password: swordfish")
    assert "abc123" not in line and "hunter2" not in line and "swordfish" not in line


def test_the_deploy_runs_it():
    assert "scripts/check_service_logs.py" in (ROOT / "scripts" / "deploy_remote.sh").read_text()
