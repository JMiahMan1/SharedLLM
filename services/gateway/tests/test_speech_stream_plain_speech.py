"""Markdown leaves a voice satellite's stream and the final reply as plain spoken sentences.

Production request (2026-11-30): a voice satellite's answer is read aloud, so the headings,
bullets, links and emoji the model writes must never reach the speech engine -- streamed
sentence by sentence and whole in the ``done`` chunk, with ``speech_rest`` still agreeing with
what was said (no double-speaking).
"""
from __future__ import annotations

import asyncio
import json
import time
from unittest.mock import AsyncMock

import pytest

import services.gateway.background_worker as bw
from services.gateway import main, orchestrator
from services.gateway.messaging import JobStatus


class MemoryJobQueue:
    """The InferenceJobQueue calls the worker and the relay make, kept in memory (chunks as JSON strings)."""

    def __init__(self):
        self.jobs: dict[str, dict] = {}
        self.chunks: dict[str, list[str]] = {}

    async def enqueue_job(self, user_id, payload, priority=0, tier="tier2"):
        job_id = f"job-{len(self.jobs) + 1}"
        # Through JSON, as Redis stores it: a payload key that does not survive this is lost in production.
        self.jobs[job_id] = json.loads(json.dumps({"job_id": job_id, "user_id": user_id, "payload": payload,
                                                   "status": JobStatus.QUEUED, "result": None, "error": None}))
        return job_id

    async def get_job_status(self, job_id):
        job = self.jobs.get(job_id)
        return json.loads(json.dumps(job)) if job else None

    async def push_chunk(self, job_id, chunk):
        self.chunks.setdefault(job_id, []).append(chunk)

    async def get_chunks(self, job_id):
        out, self.chunks[job_id] = self.chunks.get(job_id, []), []
        return out

    async def heartbeat_job(self, job_id):
        pass

    async def complete_job(self, job_id, result):
        self.jobs[job_id].update(status=JobStatus.COMPLETED, result=result)

    async def fail_job(self, job_id, error):
        self.jobs[job_id].update(status=JobStatus.FAILED, error=error)


@pytest.fixture(autouse=True)
def _fresh_tier_locks(monkeypatch):
    monkeypatch.setattr(bw, "TIER2_SEMAPHORE", asyncio.Semaphore(3))
    monkeypatch.setattr(bw, "TIER3_LOCK", asyncio.Lock())


def _quiet_orchestration(monkeypatch, model_turns, tool_results=None):
    """The real orchestrator with its network edges replaced: retrieval, history, the prompt, the tools."""
    monkeypatch.setattr(orchestrator, "_fetch_rag_context", AsyncMock(return_value=""))
    monkeypatch.setattr(orchestrator, "get_history", AsyncMock(return_value=[]))
    monkeypatch.setattr(orchestrator, "load_prompt_sync", lambda _n: "Tools: BibleRequest")
    monkeypatch.setattr(bw, "get_history", AsyncMock(return_value=[]))
    monkeypatch.setattr(bw, "update_history", AsyncMock())
    tools = list(tool_results or [])

    async def execute(action, tool_data, query, creds, workspace_id=None):
        return tools.pop(0)

    monkeypatch.setattr(orchestrator, "_execute_single_tool", execute)
    turns = iter(model_turns)

    async def call_ollama(payload, **kwargs):
        pieces = next(turns)
        cb = payload.get("chunk_callback")
        for piece, pause in pieces:
            if cb is not None:
                await cb({"type": "content", "text": piece})
            await pause() if callable(pause) else asyncio.sleep(pause)
        return {"message": {"content": "".join(p for p, _ in pieces)}}

    monkeypatch.setattr(orchestrator, "call_ollama", call_ollama)


async def _run_job_and_relay(monkeypatch, queue, payload, lines=None):
    """Enqueue, let the worker run the job, and relay it as the chat handler does."""
    monkeypatch.setattr(main, "job_queue", queue)
    job_id = await queue.enqueue_job("household", payload)
    worker = bw.RavenWorker()
    worker.job_queue = queue
    job = {"job_id": job_id, "user_id": "household", "payload": queue.jobs[job_id]["payload"]}
    work = asyncio.create_task(worker._process_inference_job(job))
    lines = [] if lines is None else lines
    async for line in main._speech_stream_gen(job_id, "m", "af_heart"):
        lines.append((time.monotonic(), json.loads(line)))
    await asyncio.wait_for(work, 5)
    return lines


def _payload(query: str, **extra) -> dict:
    return {"query": query, "model": "m", "creds": {"user": "household"}, "system": "S",
            "voice_context": {"satellite": "assist_satellite.office", "area": "Office"},
            "speech_stream": True, **extra}


_REPLY_MARKDOWN = ("## Music **Assistant** came up\n"
                   "- The lamp went dark quickly\n"
                   "- The door clicked shut\n"
                   "[Music Assistant](https://github.com/music-assistant/server) likes plain talk 🎉\n")
_REPLY_PLAIN = ("Music Assistant came up.\n"
                "The lamp went dark quickly.\n"
                "The door clicked shut.\n"
                "Music Assistant likes plain talk")


async def test_markdown_streamed_and_in_the_reply_is_spoken_plain(monkeypatch):
    pieces = _REPLY_MARKDOWN.splitlines(keepends=True)
    _quiet_orchestration(monkeypatch, [[(piece, 0.0) for piece in pieces]])
    lines = await _run_job_and_relay(monkeypatch, MemoryJobQueue(), _payload("What is on this evening?"))
    spoken = [obj["message"]["content"] for _t, obj in lines if obj.get("speech")]
    assert spoken == _REPLY_PLAIN.split("\n")
    done = lines[-1][1]
    assert done["done"] and done["reply"] == _REPLY_PLAIN
    # Everything streamed was the whole reply: nothing left to say twice.
    assert done["speech_rest"] == ""
    assert not any(mark in (done["reply"] + "".join(spoken))
                   for mark in ("**", "#", "[", "]", "(", ")", "\u2019", "`", "🎉"))


async def test_markdown_that_never_spoken_words_survives_leaves_speech_rest_exact(monkeypatch):
    """A reply dressed for the eye still says every sentence once, in order, however the gate split it."""
    _quiet_orchestration(monkeypatch, [[
        ("Look at this list:\n", 0.0),
        ("- **Fresh bread** is at the market\n", 0.0),
        ("- The stove is off ~~again~~ hmm\n", 0.0),
        ("Visit https://www.example.com/prices?today=1 for the list.", 0.0),
    ]])
    lines = await _run_job_and_relay(monkeypatch, MemoryJobQueue(), _payload("What is for lunch?"))
    done = lines[-1][1]
    assert done["reply"] == ("Look at this list:\nFresh bread is at the market.\nThe stove is off again hmm.\n"
                             "Visit example.com for the list.")
    said = " ".join(obj["message"]["content"] for _t, obj in lines if obj.get("speech"))
    said = (said + " " + done["speech_rest"]).strip().replace("\n", " ")
    assert said == done["reply"].replace("\n", " ")


async def test_a_fenced_code_block_in_the_reply_is_never_spoken(monkeypatch):
    _quiet_orchestration(monkeypatch, [[
        ("Here is the route:\n", 0.0),
        ("```python\n", 0.0),
        ("x = drive_the_lamp_off()\n", 0.0),
        ("```\n", 0.0),
        ("The lamp is dark now.\n", 0.0),
    ]])
    lines = await _run_job_and_relay(monkeypatch, MemoryJobQueue(), _payload("How does the lamp code look?"))
    said = " ".join(obj["message"]["content"] for _t, obj in lines if obj.get("speech"))
    done = lines[-1][1]
    assert "drive_the_lamp_off" not in said and "drive_the_lamp_off" not in done["reply"]
    # The sentences around the fence are still all said once (the contents inside it are gone):
    assert (said + " " + done["speech_rest"]).strip().replace("\n", " ") == \
        done["reply"].replace("\n", " ")
