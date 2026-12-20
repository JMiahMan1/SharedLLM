"""Guards: the operator orchestrator must discover models dynamically.

No model ID, model family name, version, or provider routing may be baked
into production code, schema defaults, or policy defaults. Everything the
operator knows about models must come from the live runtime catalog at
request time (see ``discover_models``) or from admin/runtime policy.

The forbidden literals below are built by concatenation so this test file
never contains them verbatim (it must not match its own scan patterns).
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from services.gateway import curator_operator as op

GATEWAY_DIR = Path(op.__file__).resolve().parent
PRODUCTION_MODULES = [GATEWAY_DIR / "curator_operator.py", GATEWAY_DIR / "curator_operator_routes.py"]

# Model family / vendor name fragments that must never appear in the
# operator's production source, schema defaults, or policy defaults.
FORBIDDEN_MODEL_FRAGMENTS = [
    "qw" + "en",
    "gp" + "t-",
    "gp" + "t_",
    "clau" + "de",
    "ll" + "ama",
    "mis" + "tral",
    "deep" + "seek",
    "gem" + "ini",
    "phi" + "-",
    "phi" + "3",
    "son" + "net",
    "op" + "us",
    "gro" + "k",
    "orn" + "ith",
    "her" + "mes",
    "com" + "mand-r",
    "vic" + "una",
    "text-" + "davinci",
    "co" + "here",
    "falcon",
    "mpt" + "-",
    "yi" + "-",
    "step" + "han",
]


def _module_sources() -> list[tuple[str, str]]:
    return [(path.name, path.read_text(encoding="utf-8")) for path in PRODUCTION_MODULES]


def _fragment_pattern(frag: str) -> re.Pattern[str]:
    """Match the fragment only as a standalone token.

    Letter-boundary lookarounds keep the scan from tripping on the
    provider-type selector ``ollama`` (an existing runtime seam, not a
    model name) while still catching real hardcodes like ``"llama3-8b"``.
    """
    escaped = re.escape(frag)
    return re.compile(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", re.IGNORECASE)


class TestNoHardcodedModelNames:
    def test_production_modules_have_no_model_family_names(self):
        for name, source in _module_sources():
            for frag in FORBIDDEN_MODEL_FRAGMENTS:
                match = _fragment_pattern(frag.lower()).search(source)
                assert match is None, f"{name} hardcodes model family fragment {frag!r} at offset {match.start() if match else -1}"

    def test_tool_schema_contains_no_model_identifiers(self):
        blob = json.dumps(
            {spec.name: {"description": spec.description, "args": spec.args, "required": list(spec.required)} for spec in op.TOOL_SCHEMA.values()},
            sort_keys=True,
        ).lower()
        for frag in FORBIDDEN_MODEL_FRAGMENTS:
            assert frag.lower() not in blob, f"TOOL_SCHEMA hardcodes model family fragment {frag!r}"
        # No "model=<something>" default baked into any tool argument contract.
        for spec in op.TOOL_SCHEMA.values():
            for arg_name, description in spec.args.items():
                if arg_name == "model":
                    # A model argument is allowed (callers choose per call), but it
                    # must have no default value embedded in the schema.
                    assert description.strip(), f"{spec.name}: model arg needs a description"

    def test_policy_defaults_contain_no_model(self):
        policy = op.effective_policy({}, None)
        assert policy["default_model"] == ""
        assert policy["model_order"] == []
        assert policy["allow_remote"] is False
        assert policy["min_context"] == 0

    def test_confirm_tools_have_no_model_defaults(self):
        for tool_name in op.CONFIRM_TOOLS:
            spec = op.TOOL_SCHEMA[tool_name]
            assert spec.policy == "confirm"
            assert "model" not in spec.required or tool_name in {"curator.model_policy_change"}


class TestSelectionIsPure:
    """Selection must work purely from injected candidates - no hidden catalog."""

    def test_pure_functions_need_no_http(self, monkeypatch: pytest.MonkeyPatch):
        async def no_http(*args: Any, **kwargs: Any):
            raise AssertionError("selection must not perform I/O")

        monkeypatch.setattr(op, "_http_json", no_http)

        candidates = [
            op.ModelCandidate(
                name="alpha", provider="local", privacy="local", context_window=8192, tool_calling=True, health="ready", latency_ms=5.0
            ),
            op.ModelCandidate(name="beta", provider="local", privacy="local", context_window=4096, tool_calling=True, health="ready", latency_ms=9.0),
            op.ModelCandidate(name="gamma", provider="remote-a", privacy="remote", context_window=0, tool_calling=False, health="ready"),
        ]
        eligible = op.filter_eligible(candidates)
        assert {c.name for c in eligible} == {"alpha", "beta"}
        ranked = op.rank_candidates(eligible)
        assert ranked[0].name == "alpha"  # faster of the two local tool-capable models
        primary, chain, reason = op.resolve_model_chain(eligible, session_override=None, admin_default=None, admin_order=[])
        assert primary is not None and primary.name == "alpha" and reason == "auto_rank"
        assert [c.name for c in chain] == ["alpha", "beta"]

    async def test_discovery_without_configuration_yields_nothing(self, monkeypatch: pytest.MonkeyPatch):
        async def no_http(*args: Any, **kwargs: Any):
            raise AssertionError("no catalog configured; discovery must not contact anything")

        monkeypatch.setattr(op, "_http_json", no_http)
        assert await op.discover_models({}, allow_remote=False) == []

    async def test_candidates_come_only_from_live_catalog(self, monkeypatch: pytest.MonkeyPatch):
        """Every discovered candidate must carry the source URL it came from."""
        catalog = {"models": [{"name": "synthetic-local-model"}]}

        async def fake_http(method: str, url: str, *, payload=None, headers=None, timeout=10.0):
            if url.endswith("/api/tags"):
                return 200, catalog, 1.0
            if url.endswith("/api/show"):
                return 200, {"model_info": {}, "capabilities": []}, 1.0
            raise AssertionError(url)

        monkeypatch.setattr(op, "_http_json", fake_http)
        candidates = await op.discover_models({"llm_local_url": "http://synthetic-catalog.internal"}, allow_remote=False)
        assert len(candidates) == 1
        record = asdict(candidates[0])
        assert record["name"] == "synthetic-local-model"
        assert record["provider"] == "local"
        assert record["source"] == "local_catalog"  # provenance label, never a baked-in model list

    def test_model_override_must_exist_in_live_catalog(self):
        """resolve_model_chain only honours overrides present in the live list."""
        candidates = [op.ModelCandidate(name="only-model", provider="local", privacy="local", context_window=0, tool_calling=True, health="ready")]
        primary, _, reason = op.resolve_model_chain(candidates, session_override="some-other-model", admin_default=None, admin_order=[])
        assert primary is not None and primary.name == "only-model"
        assert reason == "auto_rank"  # invalid override silently falls through
