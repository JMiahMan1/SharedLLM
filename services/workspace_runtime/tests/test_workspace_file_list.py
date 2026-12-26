"""The file list as the pages ask for it: deep, long, and with the date of each file."""

import os

from fastapi.testclient import TestClient

from services.workspace_runtime.tests.test_workspace_file_read_metadata import _HEADERS, _IDENTITY, _ROOT, client  # noqa: F401


def _ask(client: TestClient, **wish):  # noqa: F811
    answer = client.post("/files/list", json={"workspace_id": "readmeta_ws", "relative_path": "listing", "user_context": _IDENTITY, **wish}, headers=_HEADERS)
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_the_artifacts_page_gets_every_file_of_a_deep_workspace(client: TestClient):  # noqa: F811
    top = os.path.join(_ROOT, "readmeta_ws", "listing")
    deep = os.path.join(top, *"abcdefghijkl")
    os.makedirs(deep, exist_ok=True)
    for path in (os.path.join(deep, "song.wav"), *(os.path.join(top, f"take-{n:03d}.txt") for n in range(250))):
        with open(path, "w") as file:
            file.write("la")
    os.utime(os.path.join(deep, "song.wav"), (1_700_000_000, 1_700_000_000))
    round_trip = os.path.join(top, "a", "back")
    if not os.path.islink(round_trip):
        os.symlink(top, round_trip)

    # Exactly what the page sends.
    page = _ask(client, recursive=True, max_depth=20, max_entries=2000, include_dirs=False)
    assert len(page["entries"]) == 251 and page["truncated"] is False, "nothing left out, and a link back is not followed for ever"
    song = next(entry for entry in page["entries"] if entry["name"] == "song.wav")
    assert (song["size"], song["mtime"]) == (2, 1_700_000_000)

    short = _ask(client, recursive=True, max_depth=20, max_entries=100, include_dirs=False)
    assert len(short["entries"]) == 100 and short["truncated"] is True
