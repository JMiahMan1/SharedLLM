"""A voice satellite's reply streamed a sentence at a time: only what is safe to say before the answer ends."""
from __future__ import annotations

import json

import pytest

from services.gateway import orchestrator
from services.gateway.speech_stream import SpeechGate, speech_rest


class Sink:
    def __init__(self):
        self.chunks: list[dict] = []

    async def __call__(self, chunk):
        self.chunks.append(chunk)

    def said(self) -> list[str]:
        return [c["text"] for c in self.chunks if c.get("type") == "speech"]


async def _feed(gate: SpeechGate, text: str, size: int = 7) -> None:
    for i in range(0, len(text), size):
        await gate.feed({"type": "content", "text": text[i:i + size]})


async def test_whole_sentences_come_out_as_they_are_written():
    sink = Sink()
    gate = SpeechGate(sink, "what's the weather tomorrow")
    await gate.begin_turn()
    await _feed(gate, "Tomorrow will be sunny and warm. Expect a high of 75 degrees in the after")
    assert sink.said() == ["Tomorrow will be sunny and warm."]
    await _feed(gate, "noon. Light winds.")
    # "Light winds." is shorter than MIN_CHARS and has no end yet: it waits for the rest of the answer.
    assert sink.said() == ["Tomorrow will be sunny and warm.", "Expect a high of 75 degrees in the afternoon."]


async def test_short_sentences_and_abbreviations_are_joined_not_split():
    sink = Sink()
    gate = SpeechGate(sink, "who is on call")
    await gate.begin_turn()
    await _feed(gate, "Okay. Dr. Example is on call tonight. ")
    assert sink.said() == ["Okay. Dr. Example is on call tonight."]


async def test_a_tool_call_is_never_spoken_and_mutes_the_rest_of_its_turn():
    sink = Sink()
    gate = SpeechGate(sink, "what's on my calendar")
    await gate.begin_turn()
    await _feed(gate, 'Let me look that up for you. {"tool": "CalendarRequest", "action": "list"} Done. More words here.')
    assert sink.said() == ["Let me look that up for you."]
    assert not any("{" in s or "tool" in s.lower() for s in sink.said())
    await gate.begin_turn()  # the turn after the tool ran
    await _feed(gate, "You have two meetings tomorrow morning. ")
    assert sink.chunks[-2] == {"type": "speech_turn"}
    assert sink.said()[-1] == "You have two meetings tomorrow morning."


async def test_reasoning_is_never_spoken():
    sink = Sink()
    gate = SpeechGate(sink, "tell me a fact")
    await gate.begin_turn()
    await _feed(gate, "<think>The user wants a fact. Pick one.</think>Honey never spoils in a sealed jar. ")
    assert sink.said() == ["Honey never spoils in a sealed jar."]
    await gate.feed({"type": "thinking", "text": "more private reasoning here."})
    assert sink.said() == ["Honey never spoils in a sealed jar."]


async def test_a_device_command_is_not_streamed_so_device_claims_can_still_correct_it():
    sink = Sink()
    gate = SpeechGate(sink, "Turn off the pantry lights.")
    await gate.begin_turn()
    await _feed(gate, "The pantry lights should be off now. Anything else I can do for you? ")
    await gate.begin_turn()
    assert sink.chunks == []


async def test_the_end_of_a_prose_turn_is_said_when_the_model_call_ends():
    sink = Sink()
    gate = SpeechGate(sink, "what's the verse of the day")
    await gate.begin_turn()
    await _feed(gate, 'Today\'s verse is Psalm 23:1, "The Lord is my shepherd."')
    assert sink.said() == []  # nothing shows the sentence has ended while the model writes
    await gate.end_call()
    assert sink.said() == ['Today\'s verse is Psalm 23:1, "The Lord is my shepherd."']


async def test_a_turn_that_wrote_a_tool_call_says_nothing_at_its_end():
    sink = Sink()
    gate = SpeechGate(sink, "what's the verse of the day")
    await gate.begin_turn()
    await _feed(gate, 'Checking {"tool": "BibleRequest"')
    await gate.end_call()
    assert sink.said() == []


async def test_a_tool_named_in_prose_is_never_said():
    sink = Sink()
    gate = SpeechGate(sink, "make a notes workspace")
    await gate.begin_turn()
    await _feed(gate, "Sure, I will set that up for you now. 1. WorkspaceCreateRequest name 'notes'. 2. Done.")
    await gate.end_call()
    assert sink.said() == ["Sure, I will set that up for you now."]


async def test_a_long_first_sentence_is_said_up_to_a_clause_break():
    sink = Sink()
    gate = SpeechGate(sink, "tell me about the weather this week")
    await gate.begin_turn()
    first = ("This week starts warm and sunny across the whole valley with light winds in the morning and a "
             "few clouds by the afternoon, ")
    await _feed(gate, first + "then rain moves in on Thursday")
    assert sink.said() == [first.strip()]
    await _feed(gate, ", and the weekend clears again. ")
    assert sink.said()[-1] == "then rain moves in on Thursday, and the weekend clears again."


@pytest.mark.parametrize("reply, spoken, rest", [
    ("Sunny and warm today. High of 75.", ["Sunny and warm today."], "High of 75."),
    ("Sunny and warm today.", ["Sunny and warm today."], ""),
    ("**Sunny** and warm today. High of 75.", ["Sunny and warm today."], "High of 75."),
    ("Something else entirely.", ["Sunny and warm today."], "Something else entirely."),
    ("Nothing was said yet.", [], "Nothing was said yet."),
])
def test_the_rest_of_the_answer_is_what_was_not_said(reply, spoken, rest):
    assert speech_rest(reply, spoken) == rest


MADE_UP = "The pantry lights should be off now. Would you like me to check them again?"


async def test_the_orchestrator_streams_safe_sentences_and_returns_the_whole_answer(monkeypatch):
    async def fake_call(payload, **kwargs):
        cb = payload["chunk_callback"]
        answer = "It will be sunny tomorrow with a light breeze. Highs near seventy."
        for i in range(0, len(answer), 9) if cb is not None else ():
            await cb({"type": "content", "text": answer[i:i + 9]})
        return {"message": {"content": answer}}

    monkeypatch.setattr(orchestrator, "call_ollama", fake_call)
    monkeypatch.setattr(orchestrator, "load_prompt_sync", lambda _n: "Tools: WeatherRequest")
    sink = Sink()
    answer = await orchestrator._single_turn_inference(
        query="what's the weather tomorrow", model="m", system_prompt="S", rag_context="", history=[],
        creds=orchestrator.ResolvedCredentials(user="u"), chunk_callback=sink, speech_stream=True)
    assert answer == "It will be sunny tomorrow with a light breeze. Highs near seventy."
    # The last sentence is said once the model call ends, not held for the whole job.
    assert sink.said() == ["It will be sunny tomorrow with a light breeze.", "Highs near seventy."]
    # Without speech_stream, Turn 0 prose streams live behind the small prefix
    # gate: the UI sees the answer as it is written, exactly once.
    plain = Sink()
    await orchestrator._single_turn_inference(
        query="what's the weather tomorrow", model="m", system_prompt="S", rag_context="", history=[],
        creds=orchestrator.ResolvedCredentials(user="u"), chunk_callback=plain)
    assert len(plain.chunks) > 1
    assert "".join(c["text"] for c in plain.chunks) == answer
    assert all(c.get("type") == "content" for c in plain.chunks)


async def test_device_claims_still_correct_a_streamed_voice_answer(monkeypatch):
    async def fake_call(payload, **kwargs):
        cb = payload["chunk_callback"]
        if cb is not None:
            await cb({"type": "content", "text": MADE_UP})
        return {"message": {"content": MADE_UP}}

    monkeypatch.setattr(orchestrator, "call_ollama", fake_call)
    monkeypatch.setattr(orchestrator, "load_prompt_sync", lambda _n: "Tools: LightControlRequest")
    sink = Sink()
    answer = await orchestrator._single_turn_inference(
        query="Turn off the pantry lights.", model="m", system_prompt="S", rag_context="", history=[],
        creds=orchestrator.ResolvedCredentials(user="u"), chunk_callback=sink, speech_stream=True)
    assert answer == "I didn't switch anything just now, so I can't say it's off. Please ask me again."
    assert sink.said() == []  # the made-up claim was never streamed


class FakeQueue:
    def __init__(self, chunks, status, result=None, error=None):
        self.chunks, self.status, self.result, self.error = list(chunks), status, result, error

    async def get_job_status(self, job_id):
        return {"status": self.status, "result": self.result, "error": self.error}

    async def get_chunks(self, job_id):
        out, self.chunks = self.chunks, []
        return out


async def _lines(gen) -> list[dict]:
    return [json.loads(line) async for line in gen]


async def test_the_chat_handler_sends_sentences_then_the_rest(monkeypatch):
    from services.gateway import main
    from services.gateway.messaging import JobStatus

    chunks = [json.dumps({"type": "speech", "text": "Turned to the side first."}), json.dumps({"type": "speech_turn"}),
              json.dumps({"type": "speech", "text": "It is sunny and warm today."}),
              json.dumps({"type": "content", "text": "raw words never pass"}), "plain text never passes"]
    monkeypatch.setattr(main, "job_queue", FakeQueue(chunks, JobStatus.COMPLETED,
                                                     result="It is sunny and warm today. Highs near seventy."))
    lines = await _lines(main._speech_stream_gen("job", "m", "af_heart"))
    assert [ln["message"]["content"] for ln in lines if ln.get("speech")] == [
        "Turned to the side first.", "It is sunny and warm today."]
    done = lines[-1]
    assert done["done"] is True and done["reply"] == "It is sunny and warm today. Highs near seventy."
    assert done["speech_rest"] == "Highs near seventy." and done["voice"] == "af_heart"
    assert len(lines) == 3


async def test_a_failed_job_ends_the_speech_stream_with_its_error(monkeypatch):
    from services.gateway import main
    from services.gateway.messaging import JobStatus

    monkeypatch.setattr(main, "job_queue", FakeQueue([], JobStatus.FAILED, error="model server down"))
    lines = await _lines(main._speech_stream_gen("job", "m", None))
    assert lines == [{**lines[0], "done": True, "error": "model server down"}]
    assert "voice" not in lines[0]


def _chat_mocks(main, monkeypatch, chunks, result):
    from unittest.mock import AsyncMock, MagicMock

    from services.gateway import sentence_triggers
    from services.gateway.messaging import JobStatus

    monkeypatch.setattr(main, "resolve_identity", AsyncMock(return_value={
        "user": "household", "ha_url": "http://hub.test", "ha_token": "tok"}))
    for name, value in (("fetch_ha_entities", []), ("update_history", None), ("get_history", []),
                        ("contextualize_query", "what's the weather tomorrow"), ("decompose_command_query", []),
                        ("get_assistant_model", "qwen3:8b"), ("fetch_global_setting", "0.85"),
                        ("_recognised_speaker", None), ("_voice_for_reply", "af_heart"),
                        ("_voice_teaching_reply", None)):
        monkeypatch.setattr(main, name, AsyncMock(return_value=value))
    monkeypatch.setattr(main, "get_llm_settings", AsyncMock(return_value={
        "active_llm_provider": "ollama", "assistant_model": "qwen3:8b"}))
    monkeypatch.setattr(main, "select_system_instruction_for_query", lambda q, m: "# System instruction mock")
    monkeypatch.setattr(sentence_triggers, "ask_hub", AsyncMock(return_value=None))
    queue = FakeQueue(chunks, JobStatus.COMPLETED, result=result)
    queue.enqueue_job = AsyncMock(return_value="job-1")
    queue.get_queue_position = AsyncMock(return_value=0)
    monkeypatch.setattr(main, "job_queue", queue)

    class _Resp:
        status = 200

        async def json(self):
            return {"results": []}

    http = MagicMock()
    http.post = AsyncMock(return_value=_Resp())
    monkeypatch.setattr(main, "get_http_client", lambda: http)
    return queue


async def test_a_satellite_asking_for_speech_gets_sentences_over_http(client, monkeypatch):
    from services.gateway import main

    queue = _chat_mocks(main, monkeypatch, [json.dumps({"type": "speech", "text": "Tomorrow will be sunny and warm."})],
                        "Tomorrow will be sunny and warm. Highs near seventy.")
    body = {"query": "what's the weather tomorrow", "stream": True, "speech_stream": True,
            "voice_context": {"satellite": "assist_satellite.kitchen", "area": "Kitchen"}}
    resp = client.post("/api/chat", json=body, headers={"X-Internal-Secret": "test-secret"})
    assert resp.status_code == 200
    assert queue.enqueue_job.await_args.args[1]["speech_stream"] is True
    lines = [json.loads(ln) for ln in resp.text.splitlines() if ln.strip()]
    assert lines[0]["speech"] is True and lines[0]["message"]["content"] == "Tomorrow will be sunny and warm."
    assert lines[-1]["speech_rest"] == "Highs near seventy." and lines[-1]["voice"] == "af_heart"


async def test_speech_streaming_needs_an_internal_voice_context(client, monkeypatch):
    from services.gateway import main

    queue = _chat_mocks(main, monkeypatch, [], "Sunny.")
    body = {"query": "what's the weather tomorrow", "stream": True, "speech_stream": True,
            "voice_context": {"satellite": "assist_satellite.kitchen"}}
    client.post("/api/chat", json=body)  # no internal secret: the voice context is dropped
    assert queue.enqueue_job.await_args.args[1]["speech_stream"] is False


# -- one run, one answer: the rest and the retry never say the same words twice --------------------------
def test_a_later_turn_restating_an_earlier_sentence_only_says_what_is_new():
    """The final answer restates what an earlier turn already said ("Jarvis seems to repeat himself"):
    the overlap is not part of the rest, so the satellite does not hear it a second time."""
    assert speech_rest("The meeting is at three. I will put it on your calendar.",
                       ["Let me check that for you.", "The meeting is at three."]) == "I will put it on your calendar."


def test_an_answer_cleaned_after_its_sentences_went_out_is_not_said_again():
    """The answer was cleaned once sentences of it were already streaming: what is left of it to say
    is nothing, not the whole cleaned answer again."""
    assert speech_rest("The meeting is at three.", ["Um, the meeting is at three, I think."]) == ""


def test_a_few_shared_words_do_not_chop_the_answer():
    """A coincidental word or two is not an overlap: an answer that was replaced is still said whole."""
    assert speech_rest("I will see you at the depot.", ["The depot is closed on Sunday."]) == "I will see you at the depot."


async def test_a_retried_model_call_does_not_say_a_sentence_twice():
    """An inference attempt that fails mid-stream is retried and re-streams what it had written:
    the gate remembers what this job said, so the satellite hears each sentence once."""
    sink = Sink()
    gate = SpeechGate(sink, "what's the weather tomorrow")
    await gate.begin_turn()
    await _feed(gate, "It will be sunny tomorrow with highs near seventy. ")
    assert sink.said() == ["It will be sunny tomorrow with highs near seventy."]
    await gate.begin_turn()  # the attempt failed; the orchestrator retries the model call
    await _feed(gate, "It will be sunny tomorrow with highs near seventy. ")
    await gate.end_call()
    assert sink.said() == ["It will be sunny tomorrow with highs near seventy."]


async def test_the_relay_says_a_re_sent_sentence_once_and_rests_against_every_turn(monkeypatch):
    """The relay keeps every sentence said in every turn (a ``speech_turn`` marker does not forget
    them) and never sends the satellite the same cleaned sentence twice."""
    from services.gateway import main
    from services.gateway.messaging import JobStatus

    first = json.dumps({"type": "speech", "text": "Let me check that for you."})
    chunks = [first, json.dumps({"type": "speech_turn"}), first,
              json.dumps({"type": "speech", "text": "The meeting is at three."}),
              json.dumps({"type": "speech_turn"}),
              json.dumps({"type": "speech", "text": "I will put it on your calendar."})]
    monkeypatch.setattr(main, "job_queue", FakeQueue(chunks, JobStatus.COMPLETED,
                                                     result="Let me check that for you. The meeting is at three. "
                                                            "I will put it on your calendar."))
    lines = await _lines(main._speech_stream_gen("job", "m", "af_heart"))
    assert [ln["message"]["content"] for ln in lines if ln.get("speech")] == [
        "Let me check that for you.", "The meeting is at three.", "I will put it on your calendar."]
    assert lines[-1]["speech_rest"] == ""  # every turn's words count: the whole answer was already said


async def test_a_repeated_request_for_one_run_joins_its_job(client, monkeypatch):
    """One voice run, one job: the hub names its run (``voice_context.run_id``), and a request that
    repeats a run already under way (a retried POST) joins that job instead of starting a second
    model run that would say the same answer twice."""
    from services.gateway import main

    monkeypatch.setattr(main, "_run_jobs", {})
    queue = _chat_mocks(main, monkeypatch,
                        [json.dumps({"type": "speech", "text": "Tomorrow will be sunny and warm."})],
                        "Tomorrow will be sunny and warm. Highs near seventy.")
    body = {"query": "what's the weather tomorrow", "stream": True, "speech_stream": True,
            "voice_context": {"satellite": "assist_satellite.kitchen", "run_id": "ab12cd34"}}
    headers = {"X-Internal-Secret": "test-secret"}
    first = client.post("/api/chat", json=body, headers=headers)
    second = client.post("/api/chat", json=body, headers=headers)
    assert first.status_code == 200 and second.status_code == 200
    assert queue.enqueue_job.await_count == 1  # the second request joined the first run's job
    assert queue.enqueue_job.await_args.args[1]["voice_context"]["run_id"] == "ab12cd34"
    for resp in (first, second):
        lines = [json.loads(ln) for ln in resp.text.splitlines() if ln.strip()]
        assert lines[-1]["done"] is True and lines[-1]["reply"] == "Tomorrow will be sunny and warm. Highs near seventy."
