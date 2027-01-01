"""Focused tests for check_all_updates: cache, bounded concurrency, and error handling."""
from __future__ import annotations

from types import SimpleNamespace

from services.control_plane import main as cp_main


def _container(name, service, image_ref, digests, status="running"):
    labels = {"com.docker.compose.service": service}
    return SimpleNamespace(
        name=name,
        status=status,
        labels=labels,
        attrs={"Config": {"Image": image_ref}},
        image=SimpleNamespace(tags=[image_ref], attrs={"RepoDigests": [f"{image_ref.split(':')[0]}@{d}" for d in digests]}),
    )


def _reset_updates_state():
    cp_main._update_first_seen.clear()
    cp_main._registry_down["since"] = None
    cp_main._updates_cache["at"] = 0.0
    cp_main._updates_cache["result"] = None


class TestCheckAllUpdates:
    def test_cache_prevents_repeated_registry_calls(self, monkeypatch):
        _reset_updates_state()
        calls = []

        def fake_remote(ref, token=None, timeout=None):
            calls.append(ref)
            return "sha256:remote"

        containers = [
            _container("sharedllm_ui", "ui", "ghcr.io/o/sharedllm-ui:latest", ["sha256:local"]),
        ]
        monkeypatch.setattr(cp_main, "client", SimpleNamespace(containers=SimpleNamespace(list=lambda all=True: containers)))
        monkeypatch.setattr(cp_main, "_github_token", lambda: None)
        monkeypatch.setattr(cp_main.registry, "remote_digest", fake_remote)
        monkeypatch.setattr(cp_main, "UPDATE_CHECK_TTL_SECONDS", 120.0)

        r1 = cp_main.check_all_updates()
        r2 = cp_main.check_all_updates()

        assert len(calls) == 1
        assert r1 == r2
        assert r1["checked"] == 1
        assert r1["services"][0]["service"] == "ui"

    def test_digest_only_local_image_reports_no_image_tag_without_registry_call(self, monkeypatch):
        _reset_updates_state()
        calls = []

        def fake_remote(ref, token=None, timeout=None):
            calls.append(ref)
            return "sha256:remote"

        # sha256 config + sha256 compose label + no real tags => no ref => no registry call
        container = SimpleNamespace(
            name="sharedllm_localonly",
            status="running",
            labels={"com.docker.compose.service": "localonly", "com.docker.compose.image": "sha256:cafebabe"},
            attrs={"Config": {"Image": "sha256:deadbeef"}},
            image=SimpleNamespace(tags=[], attrs={"RepoDigests": []}),
        )
        monkeypatch.setattr(cp_main, "client", SimpleNamespace(containers=SimpleNamespace(list=lambda all=True: [container])))
        monkeypatch.setattr(cp_main, "_github_token", lambda: None)
        monkeypatch.setattr(cp_main.registry, "remote_digest", fake_remote)
        monkeypatch.setattr(cp_main, "UPDATE_CHECK_TTL_SECONDS", 0.0)

        result = cp_main.check_all_updates()
        assert calls == []
        assert result["checked"] == 1
        entry = result["services"][0]
        assert entry["service"] == "localonly"
        assert entry["check_error"] == "no_image_tag"
        assert "library/sha256" not in str(entry.get("image"))

    def test_registry_unreachable_marks_remaining_without_per_container_spam(self, monkeypatch):
        _reset_updates_state()
        calls = []

        def fake_remote(ref, token=None, timeout=None):
            calls.append(ref)
            raise cp_main.registry.RegistryUnreachable("dns")

        containers = [
            _container("sharedllm_a", "a", "ghcr.io/o/sharedllm-a:latest", ["sha256:a"]),
            _container("sharedllm_b", "b", "ghcr.io/o/sharedllm-b:latest", ["sha256:b"]),
        ]
        monkeypatch.setattr(cp_main, "client", SimpleNamespace(containers=SimpleNamespace(list=lambda all=True: containers)))
        monkeypatch.setattr(cp_main, "_github_token", lambda: None)
        monkeypatch.setattr(cp_main.registry, "remote_digest", fake_remote)
        monkeypatch.setattr(cp_main, "UPDATE_CHECK_TTL_SECONDS", 0.0)
        monkeypatch.setattr(cp_main, "UPDATE_CHECK_WORKERS", 1)

        result = cp_main.check_all_updates()
        assert result["check_error"] == "registry_unreachable"
        # with workers=1 and shared registry_down, second should be skipped
        assert len(calls) == 1
        assert all(s["check_error"] == "registry_unreachable" for s in result["services"])

    def test_parallel_check_preserves_schema_and_detects_update(self, monkeypatch):
        _reset_updates_state()

        def fake_remote(ref, token=None, timeout=None):
            return "sha256:new"

        containers = [
            _container("sharedllm_ui", "ui", "ghcr.io/o/sharedllm-ui:latest", ["sha256:old"]),
            _container("sharedllm_rag", "rag", "ghcr.io/o/sharedllm-rag:latest", ["sha256:new"]),
        ]
        monkeypatch.setattr(cp_main, "client", SimpleNamespace(containers=SimpleNamespace(list=lambda all=True: containers)))
        monkeypatch.setattr(cp_main, "_github_token", lambda: None)
        monkeypatch.setattr(cp_main.registry, "remote_digest", fake_remote)
        monkeypatch.setattr(cp_main, "UPDATE_CHECK_TTL_SECONDS", 0.0)
        monkeypatch.setattr(cp_main, "UPDATE_SETTLE_SECONDS", 0.0)

        result = cp_main.check_all_updates()
        assert result["checked"] == 2
        assert result["updates_available"] == 1
        by = {s["service"]: s for s in result["services"]}
        assert by["ui"]["has_update"] is True
        assert by["ui"]["remote_digest"] == "sha256:new"
        assert by["rag"]["has_update"] is False
        # schema keys preserved
        for s in result["services"]:
            for k in ("service", "container_name", "image", "current_digest", "remote_digest", "has_update", "check_error", "status"):
                assert k in s

    def test_genuine_digest_failure_is_reported_cleanly(self, monkeypatch):
        _reset_updates_state()

        def fake_remote(ref, token=None, timeout=None):
            return None  # registry answered but no digest

        containers = [_container("sharedllm_ui", "ui", "ghcr.io/o/sharedllm-ui:latest", ["sha256:old"])]
        monkeypatch.setattr(cp_main, "client", SimpleNamespace(containers=SimpleNamespace(list=lambda all=True: containers)))
        monkeypatch.setattr(cp_main, "_github_token", lambda: None)
        monkeypatch.setattr(cp_main.registry, "remote_digest", fake_remote)
        monkeypatch.setattr(cp_main, "UPDATE_CHECK_TTL_SECONDS", 0.0)

        result = cp_main.check_all_updates()
        entry = result["services"][0]
        assert entry["has_update"] is False
        assert entry["check_error"] == "digest_unavailable"
