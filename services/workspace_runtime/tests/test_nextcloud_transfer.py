"""Copy-on-import transfers between workspaces, Nextcloud and notes."""

import json
import os
import shutil

import pytest
from fastapi.testclient import TestClient
from sqlmodel import SQLModel, StaticPool, create_engine

import services.workspace_runtime.main  # noqa: F401
from services.workspace_runtime.tests.test_nextcloud_sync import FakeRemote

_TEST_WS_ROOT = os.path.abspath(".tmp/workspaces-transfer")
os.makedirs(_TEST_WS_ROOT, exist_ok=True)

H = {"X-Internal-Secret": "test-secret"}
NC_USER = {
    "user": "alice",
    "is_admin": False,
    "nextcloud_url": "https://cloud.example.com",
    "nextcloud_user": "alice",
    "nextcloud_pass": "pw",
}


@pytest.fixture
def remote():
    return FakeRemote()


@pytest.fixture
def client(monkeypatch, remote):
    import services.workspace_runtime.database as database
    import services.workspace_runtime.main as main
    import services.workspace_runtime.sync_ops as sync_ops

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setenv("WORKSPACE_RUNTIME_ROOT", _TEST_WS_ROOT)
    monkeypatch.setattr(main, "WORKSPACE_ROOT", main.Path(_TEST_WS_ROOT))

    real_client = sync_ops._nextcloud_client

    def fake_client(identity):
        real_client(identity)
        return remote

    monkeypatch.setattr(sync_ops, "_nextcloud_client", fake_client)
    shutil.rmtree(_TEST_WS_ROOT, ignore_errors=True)
    os.makedirs(_TEST_WS_ROOT, exist_ok=True)
    yield TestClient(main.app)
    shutil.rmtree(_TEST_WS_ROOT, ignore_errors=True)


def _create(client, **fields):
    body = {"id": "nc_ws", "display_name": "NC", "local_path": "nc_ws", "scope": "user", **fields}
    return client.post("/workspaces", json=body, headers=H)


def _ws(client, ws_id="nc_ws"):
    resp = client.get("/workspaces", headers=H)
    return next(w for w in resp.json()["workspaces"] if w["id"] == ws_id)


# ---------------------------------------------------------------------------
# nextcloud_list
# ---------------------------------------------------------------------------


def test_nextcloud_list_clean_paths(client, remote):
    assert _create(client).status_code == 200
    remote.put("/Work/NC/Documents/foo.txt", b"hello")
    remote.put("/Work/NC/Documents/sub", None)
    remote.put("/Work/NC/Documents/sub/bar.txt", b"bar")

    resp = client.post(
        "/nextcloud/list",
        json={"workspace_id": "nc_ws", "path": "/Work/NC", "user_context": NC_USER},
        headers=H,
    )
    assert resp.status_code == 200, resp.text
    entries = resp.json()["entries"]
    paths = [e["path"] for e in entries]
    assert all("/remote.php/dav/files" not in p for p in paths)
    assert "/Work/NC/Documents" in paths or any("Documents" in p for p in paths)


def test_nextcloud_list_rejects_traversal(client, remote):
    assert _create(client).status_code == 200
    resp = client.post(
        "/nextcloud/list",
        json={"workspace_id": "nc_ws", "path": "../etc", "user_context": NC_USER},
        headers=H,
    )
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# nextcloud_import
# ---------------------------------------------------------------------------


def test_nextcloud_import_single_file(client, remote):
    assert _create(client).status_code == 200
    remote.put("/Work/NC/remote.txt", b"from cloud")

    resp = client.post(
        "/nextcloud/import",
        json={"workspace_id": "nc_ws", "remote_path": "/Work/NC/remote.txt", "user_context": NC_USER},
        headers=H,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "SUCCESS"
    dest = body["dest_path"]
    assert os.path.exists(os.path.join(_TEST_WS_ROOT, "nc_ws", dest))
    with open(os.path.join(_TEST_WS_ROOT, "nc_ws", dest), "rb") as fh:
        assert fh.read() == b"from cloud"
    # source untouched
    assert remote.items["/Work/NC/remote.txt"] == b"from cloud"
    # origin recorded
    sidecar = os.path.join(_TEST_WS_ROOT, "nc_ws", ".jarvis_imports.json")
    with open(sidecar) as _fh:
        origins = json.load(_fh)
    assert any(m.get("source_kind") == "nextcloud" for m in origins.values())


def test_nextcloud_import_folder(client, remote):
    assert _create(client).status_code == 200
    remote.put("/Work/NC/folder/a.txt", b"a")
    remote.put("/Work/NC/folder/sub/b.txt", b"b")

    resp = client.post(
        "/nextcloud/import",
        json={"workspace_id": "nc_ws", "remote_path": "/Work/NC/folder", "dest_path": "imported/folder", "user_context": NC_USER},
        headers=H,
    )
    assert resp.status_code == 200, resp.text
    assert os.path.exists(os.path.join(_TEST_WS_ROOT, "nc_ws", "imported/folder/a.txt"))
    assert os.path.exists(os.path.join(_TEST_WS_ROOT, "nc_ws", "imported/folder/sub/b.txt"))
    assert remote.items.get("/Work/NC/folder/a.txt") == b"a"


def test_nextcloud_import_refuses_overwrite(client, remote):
    assert _create(client).status_code == 200
    remote.put("/Work/NC/remote.txt", b"from cloud")
    # first import
    client.post(
        "/nextcloud/import",
        json={"workspace_id": "nc_ws", "remote_path": "/Work/NC/remote.txt", "dest_path": "x.txt", "user_context": NC_USER},
        headers=H,
    )
    # second without overwrite -> 409
    resp = client.post(
        "/nextcloud/import",
        json={"workspace_id": "nc_ws", "remote_path": "/Work/NC/remote.txt", "dest_path": "x.txt", "user_context": NC_USER},
        headers=H,
    )
    assert resp.status_code == 409
    # with overwrite -> success
    resp2 = client.post(
        "/nextcloud/import",
        json={"workspace_id": "nc_ws", "remote_path": "/Work/NC/remote.txt", "dest_path": "x.txt", "overwrite_workspace": True, "user_context": NC_USER},
        headers=H,
    )
    assert resp2.status_code == 200


def test_nextcloud_import_traversal_rejected(client, remote):
    assert _create(client).status_code == 200
    remote.put("/Work/NC/remote.txt", b"x")
    resp = client.post(
        "/nextcloud/import",
        json={"workspace_id": "nc_ws", "remote_path": "/Work/NC/../secret.txt", "user_context": NC_USER},
        headers=H,
    )
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# nextcloud_export
# ---------------------------------------------------------------------------


def test_nextcloud_export_file(client, remote):
    assert _create(client).status_code == 200
    p = os.path.join(_TEST_WS_ROOT, "nc_ws", "local.txt")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as fh:
        fh.write("from ws")

    resp = client.post(
        "/nextcloud/export",
        json={"workspace_id": "nc_ws", "workspace_path": "local.txt", "remote_path": "/Work/NC/out.txt", "user_context": NC_USER},
        headers=H,
    )
    assert resp.status_code == 200, resp.text
    assert remote.items.get("/Work/NC/out.txt") == b"from ws"


def test_nextcloud_export_folder(client, remote):
    assert _create(client).status_code == 200
    d = os.path.join(_TEST_WS_ROOT, "nc_ws", "fld")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "a.txt"), "w") as fh:
        fh.write("a")
    # sidecar should be ignored
    with open(os.path.join(d, ".jarvis_imports.json"), "w") as fh:
        fh.write("{}")

    resp = client.post(
        "/nextcloud/export",
        json={"workspace_id": "nc_ws", "workspace_path": "fld", "remote_path": "/Work/NC/fld", "user_context": NC_USER},
        headers=H,
    )
    assert resp.status_code == 200, resp.text
    assert remote.items.get("/Work/NC/fld/a.txt") == b"a"
    assert "/Work/NC/fld/.jarvis_imports.json" not in remote.items


def test_nextcloud_export_409_exists(client, remote):
    assert _create(client).status_code == 200
    remote.put("/Work/NC/out.txt", b"existing")
    p = os.path.join(_TEST_WS_ROOT, "nc_ws", "local.txt")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as fh:
        fh.write("from ws")

    resp = client.post(
        "/nextcloud/export",
        json={"workspace_id": "nc_ws", "workspace_path": "local.txt", "remote_path": "/Work/NC/out.txt", "user_context": NC_USER},
        headers=H,
    )
    assert resp.status_code == 409
    body = resp.json()
    assert body.get("exists") is True
    assert body.get("remote_path") == "/Work/NC/out.txt"

    # overwrite True works
    resp2 = client.post(
        "/nextcloud/export",
        json={"workspace_id": "nc_ws", "workspace_path": "local.txt", "remote_path": "/Work/NC/out.txt", "overwrite": True, "user_context": NC_USER},
        headers=H,
    )
    assert resp2.status_code == 200
    assert remote.items.get("/Work/NC/out.txt") == b"from ws"


def test_nextcloud_export_rejects_root(client, remote):
    assert _create(client).status_code == 200
    p = os.path.join(_TEST_WS_ROOT, "nc_ws", "local.txt")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as fh:
        fh.write("from ws")
    resp = client.post(
        "/nextcloud/export",
        json={"workspace_id": "nc_ws", "workspace_path": "local.txt", "remote_path": "/", "user_context": NC_USER},
        headers=H,
    )
    assert resp.status_code == 400
    assert "Refusing to overwrite Nextcloud root" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# nextcloud_delete_source
# ---------------------------------------------------------------------------


def test_nextcloud_delete_source_requires_confirm(client, remote):
    assert _create(client).status_code == 200
    remote.put("/Work/NC/src.txt", b"x")
    resp = client.post(
        "/nextcloud/delete-source",
        json={"workspace_id": "nc_ws", "remote_path": "/Work/NC/src.txt", "confirm": False, "user_context": NC_USER},
        headers=H,
    )
    assert resp.status_code == 400


def test_nextcloud_delete_source_rejects_root(client, remote):
    assert _create(client).status_code == 200
    resp = client.post(
        "/nextcloud/delete-source",
        json={"workspace_id": "nc_ws", "remote_path": "/", "confirm": True, "user_context": NC_USER},
        headers=H,
    )
    assert resp.status_code == 400
    assert "Refusing to delete Nextcloud root" in resp.json()["detail"]


def test_nextcloud_delete_source_deletes_and_cleans_origin(client, remote):
    assert _create(client).status_code == 200
    remote.put("/Work/NC/src.txt", b"x")
    # import to create origin
    client.post(
        "/nextcloud/import",
        json={"workspace_id": "nc_ws", "remote_path": "/Work/NC/src.txt", "dest_path": "src.txt", "user_context": NC_USER},
        headers=H,
    )
    # delete source via workspace_path
    resp = client.post(
        "/nextcloud/delete-source",
        json={"workspace_id": "nc_ws", "workspace_path": "src.txt", "confirm": True, "user_context": NC_USER},
        headers=H,
    )
    assert resp.status_code == 200, resp.text
    assert "/Work/NC/src.txt" not in remote.items
    sidecar = os.path.join(_TEST_WS_ROOT, "nc_ws", ".jarvis_imports.json")
    with open(sidecar) as _fh:
        origins = json.load(_fh)
    assert "src.txt" not in origins


# ---------------------------------------------------------------------------
# notes_import
# ---------------------------------------------------------------------------


def test_notes_import(client, remote):
    assert _create(client).status_code == 200
    resp = client.post(
        "/notes/import",
        json={"workspace_id": "nc_ws", "source_path": "Notes/Hello.md", "content": "# Hello", "user_context": NC_USER},
        headers=H,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    dest = body["dest_path"]
    assert os.path.exists(os.path.join(_TEST_WS_ROOT, "nc_ws", dest))
    with open(os.path.join(_TEST_WS_ROOT, "nc_ws", dest)) as fh:
        assert fh.read() == "# Hello"
    sidecar = os.path.join(_TEST_WS_ROOT, "nc_ws", ".jarvis_imports.json")
    with open(sidecar) as _fh:
        origins = json.load(_fh)
    assert any(m.get("source_kind") == "note" for m in origins.values())


def test_notes_import_refuses_overwrite(client, remote):
    assert _create(client).status_code == 200
    client.post(
        "/notes/import",
        json={"workspace_id": "nc_ws", "source_path": "Notes/Hello.md", "content": "# Hello", "dest_path": "n.md", "user_context": NC_USER},
        headers=H,
    )
    resp = client.post(
        "/notes/import",
        json={"workspace_id": "nc_ws", "source_path": "Notes/Hello.md", "content": "# Hello2", "dest_path": "n.md", "user_context": NC_USER},
        headers=H,
    )
    assert resp.status_code == 409
    resp2 = client.post(
        "/notes/import",
        json={"workspace_id": "nc_ws", "source_path": "Notes/Hello.md", "content": "# Hello2", "dest_path": "n.md", "overwrite_workspace": True, "user_context": NC_USER},
        headers=H,
    )
    assert resp2.status_code == 200
    with open(os.path.join(_TEST_WS_ROOT, "nc_ws", "n.md")) as fh:
        assert fh.read() == "# Hello2"
