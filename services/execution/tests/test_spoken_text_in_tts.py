"""Markdown never reaches the speech engine: ``text_to_speech`` speaks plain sentences or nothing.

A storybook keeps its own narration (``_generate_storybook``); any other caller -- timers, talks,
broadcasts, announcements through Kokoro or the local Piper fallback -- gets Markdown, list
markers, links and symbols cleaned out before an engine hears a word of it.
"""

from services.execution import piper_tts, tts


class FakeEngine:
    def _normalize_text(self, text):
        return text

    async def generate(self, text, voice, storybook=False):
        return b"KOKORO"


async def test_markdown_never_reaches_the_piper_engine(monkeypatch):
    spoken, generated = [], []

    async def fake_piper(text, voice):
        spoken.append(text)
        return b"PIPER"

    monkeypatch.setattr(tts, "get_tts_engine", lambda: FakeEngine())
    monkeypatch.setattr(piper_tts, "synthesize", fake_piper)
    assert await tts.text_to_speech(
        "**Note:** turn off\n- Wash the dishes\n# And the stars", voice="piper:en_US-test-medium"
    ) == b"PIPER"
    assert spoken == ["Note: turn off\nWash the dishes.\nAnd the stars."]
    assert generated == []


async def test_markdown_never_reaches_kokoro_generate(monkeypatch):
    generated = []

    class GeneratingEngine(FakeEngine):
        async def generate(self, text, voice, storybook=False):
            generated.append(text)
            return b"KOKORO"

    monkeypatch.setattr(tts, "get_tts_engine", lambda: GeneratingEngine())
    monkeypatch.setattr(tts, "speech_server", lambda: None)
    assert await tts.text_to_speech(
        "## Lights:\n- **Turn off** the lamp 🎉 | visit https://www.example.com/shop", voice="af_heart"
    ) == b"KOKORO"
    assert generated == ["Lights:\nTurn off the lamp visit example.com."]


async def test_a_storybook_still_gets_its_own_words(monkeypatch):
    generated = []

    class StorybookEngine(FakeEngine):
        async def generate(self, text, voice, storybook=False):
            generated.append((text, storybook))
            return b"KOKORO"

    monkeypatch.setattr(tts, "get_tts_engine", lambda: StorybookEngine())
    assert await tts.text_to_speech("Once upon **a** time", storybook=True) == b"KOKORO"
    assert generated == [("Once upon **a** time", True)]
