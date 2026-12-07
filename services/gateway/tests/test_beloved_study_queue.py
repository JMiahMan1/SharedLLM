"""Queueing a Beloved study when the Librarian model is unavailable."""
import fakeredis
import pytest

from services.gateway import beloved_studies, beloved_study_queue, private_chat
from services.gateway.tests.test_beloved_studies import BASE, DAY, TOKEN, _choose, _prepare
from services.gateway.tests.test_private_chat import PEOPLE, _as, _create, env  # noqa: F401


@pytest.fixture
def studies(env, monkeypatch):  # noqa: F811  (the imported fixture)
    async def people():
        return dict(PEOPLE)

    monkeypatch.setattr(private_chat, "_people", people)
    assert _create(env).status_code == 200
    return env


@pytest.fixture
def fake_redis(monkeypatch):
    store = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(beloved_study_queue, "_redis", lambda: store)
    return store


class _FakeJobQueue:
    def __init__(self):
        self.jobs = []

    async def enqueue_job(self, user_id, payload, priority=None, tier=None):
        self.jobs.append({"user_id": user_id, "payload": payload})
        return f"job-{len(self.jobs)}"


@pytest.fixture
def fake_job_queue(monkeypatch):
    queue = _FakeJobQueue()

    async def get_queue():
        return queue

    monkeypatch.setattr(beloved_study_queue, "_job_queue", get_queue)
    return queue


@pytest.fixture
def no_model_check(monkeypatch):
    async def not_down():
        return False

    monkeypatch.setattr(beloved_study_queue, "household_model_down", not_down)


def _model_unavailable(monkeypatch):
    async def model_unavailable(messages):
        raise beloved_studies.StudyModelUnavailable(
            "The household model could not write the study just now."
        )

    monkeypatch.setattr(beloved_studies, "_llm_json", model_unavailable)


# --- The model is unavailable: queue, and dedupe on (token, day) ---------------


def test_generate_queues_the_study_when_the_model_cannot_write_it(
    studies, monkeypatch, fake_redis, fake_job_queue, no_model_check,
):
    _prepare(monkeypatch)
    _model_unavailable(monkeypatch)
    assert _choose(studies["client"]).status_code == 200
    c = studies["client"]
    resp = c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex"))
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["queued"] is True
    assert data["day"] == DAY
    assert "message" in data
    # A second request for the same day is a duplicate: the queued status,
    # not a second job.
    resp2 = c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("sam"))
    assert resp2.status_code == 200, resp2.text
    assert resp2.json()["queued"] is True
    assert resp2.json()["day"] == DAY
    assert len(fake_job_queue.jobs) == 1
    payload = fake_job_queue.jobs[0]["payload"]
    assert payload["job"] == "beloved_study"
    assert payload["token"] == TOKEN
    assert payload["day"] == DAY
    assert payload["advance"] is False
    assert payload["force"] is False
    assert payload["background"] is True


def test_generate_returns_the_study_when_the_model_is_available(
    studies, monkeypatch, fake_redis, fake_job_queue, no_model_check,
):
    _prepare(monkeypatch)
    assert _choose(studies["client"]).status_code == 200
    c = studies["client"]
    resp = c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex"))
    assert resp.status_code == 200, resp.text
    study = resp.json()["study"]
    assert study["day"] == DAY
    assert study["title"] == "A Covenant of Grace"
    assert fake_job_queue.jobs == []


def test_generate_keeps_the_503_for_other_study_problems(
    studies, monkeypatch, fake_redis, fake_job_queue, no_model_check,
):
    _prepare(monkeypatch)

    async def excerpt(_path, book, section):
        raise beloved_studies.StudyUnavailable("unreadable")

    monkeypatch.setattr(beloved_studies, "_calibre_excerpt", excerpt)
    assert _choose(studies["client"]).status_code == 200
    c = studies["client"]
    resp = c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex"))
    assert resp.status_code == 503
    assert resp.json()["detail"] == "No readable section was found in the selected Calibre books."
    assert fake_job_queue.jobs == []


# --- The background job runs the study and spends the slot --------------------


class _StubJobQueue:
    def __init__(self):
        self.completed = []
        self.failed = []
        self.requeued = []

    async def complete_job(self, job_id, result):
        self.completed.append((job_id, result))

    async def fail_job(self, job_id, error, detail=None):
        self.failed.append((job_id, error))

    async def requeue_job(self, job_id, note=""):
        self.requeued.append((job_id, note))


async def test_the_study_job_runs_generate_and_releases_the_slot(
    studies, monkeypatch, fake_redis, no_model_check,
):
    from services.gateway import background_worker as bw

    async def fake_generate(token, day, *, advance=False, force=False):
        return {"day": day, "title": "Queued Study"}

    monkeypatch.setattr(beloved_studies, "generate", fake_generate)
    worker = bw.RavenWorker()
    stub = _StubJobQueue()
    worker.job_queue = stub
    assert await beloved_study_queue.claim_slot(TOKEN, DAY)
    job = {
        "job_id": "job-1",
        "payload": {"job": "beloved_study", "token": TOKEN, "day": DAY,
                     "advance": False, "force": False, "background": True},
    }
    await worker._process_inference_job(job)
    assert stub.completed == [("job-1", {"study": {"day": DAY, "title": "Queued Study"}})]
    assert not await beloved_study_queue.slot_exists(TOKEN, DAY)


async def test_a_study_job_that_still_has_no_model_is_put_back(
    studies, monkeypatch, fake_redis, no_model_check,
):
    from services.gateway import background_worker as bw

    async def fake_generate(token, day, *, advance=False, force=False):
        raise beloved_studies.StudyModelUnavailable(
            "The household model could not write the study just now."
        )

    monkeypatch.setattr(beloved_studies, "generate", fake_generate)
    worker = bw.RavenWorker()
    stub = _StubJobQueue()
    worker.job_queue = stub
    assert await beloved_study_queue.claim_slot(TOKEN, DAY)
    job = {
        "job_id": "job-2",
        "payload": {"job": "beloved_study", "token": TOKEN, "day": DAY,
                     "advance": False, "force": False, "background": True},
    }
    await worker._process_inference_job(job)
    assert stub.requeued and not stub.completed
    # The (token, day) slot stays claimed while the job waits for the model.
    assert await beloved_study_queue.slot_exists(TOKEN, DAY)


def test_a_study_already_queued_is_reported_even_when_the_model_is_up(
    studies, monkeypatch, fake_redis, fake_job_queue, no_model_check,
):
    _prepare(monkeypatch)
    assert _choose(studies["client"]).status_code == 200
    # A slot is already claimed (a study is pending or running for this
    # day), even though the model is available right now.
    fake_redis.set(beloved_study_queue.slot_key(TOKEN, DAY), "1")
    c = studies["client"]
    resp = c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex"))
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["queued"] is True
    assert data["day"] == DAY
    assert "message" in data
    assert fake_job_queue.jobs == []


def test_permanent_model_error_is_reported_immediately_instead_of_queued(
    studies, monkeypatch, fake_redis, fake_job_queue, no_model_check,
):
    _prepare(monkeypatch)

    async def missing_model(_messages):
        raise beloved_studies.StudyUnavailable(
            "Librarian model (Qwen4-bad) failed: HTTP 404: Model Qwen4-bad:latest not found"
        )

    monkeypatch.setattr(beloved_studies, "_llm_json", missing_model)
    assert _choose(studies["client"]).status_code == 200
    resp = studies["client"].post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex"))
    assert resp.status_code == 503
    assert "Librarian model (Qwen4-bad) failed: HTTP 404" in resp.json()["detail"]
    assert fake_job_queue.jobs == []
