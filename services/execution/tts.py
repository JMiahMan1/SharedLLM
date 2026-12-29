import asyncio
import logging
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import numpy as np

from services import config as _config
from services.common.backend_health import BackendHealth, Settings
from services.common.spoken_text import plain_speech
from services.config import MODELS_DIR
from services.execution import piper_tts

if TYPE_CHECKING:
    pass  # pyright: ignore[reportMissingImports,reportUnusedImport]

log = logging.getLogger("execution.tts")

# Kokoro-v1.0 (ONNX) through pykokoro 0.10.x. The engine needs three files: the
# model, the voice style pack, and the phoneme vocabulary the 0.10 API made a
# hard requirement. pykokoro auto-splits phoneme batches at the model's
# ~510-token cap and re-joins them, so long texts need no manual chunking.
#
# Pauses are ours to place. The 0.10 API dropped every pause knob the old one
# had (GenerationConfig carries only lang/speed/seed now) and dropped SSMD
# (Speech Synthesis Markdown) entirely, so a ``...500ms`` break token would be
# phonemized as words rather than rendered as silence. Narrator-structure beats
# are therefore marked with _PAUSE_MARK while the text is prepared, and
# _synthesize pays them out as real silence. SSMD arriving from a caller is
# translated the same way rather than read aloud; punctuation inside a segment
# is the phonemizer's own business.
PAUSE_STRUCTURE = 0.55  # seconds of silence after titles/headers, list items, and references
SAMPLE_RATE_HZ = 24000
#: Kokoro on a graphics card: alpaca's audio server (``POST /api/tts``), the same Kokoro model
#: and voices, about 0.5 s for a reply that takes this host's CPU 12 s. Read once, at start;
#: unset, everything is spoken here. A reply the card cannot take (down, too long, an error) is
#: spoken here instead, and the log says why.
def speech_server() -> str:
    """alpaca's audio server (the speech_server_url setting, else .env), or "" to speak here."""
    return str(_config.SPEECH_SERVER_URL or "").strip().rstrip("/")
#: The audio server refuses more than 4000 characters; a longer passage (the reader) stays here.
GPU_MAX_CHARS = 3800
#: A cold card loads Kokoro in ~15 s; past this the reply is spoken here.
GPU_TIMEOUT_S = 30.0
#: The GPU box's audio server, up or down (services/common/backend_health.py). While it is
#: off every reply is spoken here at once, instead of each one first waiting out a connect
#: timeout and logging a warning.
SPEECH_HEALTH = BackendHealth("speech_server", "Jarvis's voice on the graphics card", probe_path="/health",
                              settings=Settings.from_env(), logger=log)

#: Voices worth naming in the voice pickers, by id. The Parable Party announcer is alpaca's
#: game-show voice (``arcade/announcer.py``), a blend of three British Kokoro voices.
FEATURED_VOICES = {"bm_fable,bm_lewis,bm_george": "Parable Party announcer"}
#: The storybook needs Kokoro voices; it narrates with this one when the default voice is Piper's.
KOKORO_FALLBACK_NARRATOR = "bm_george"
KOKORO_CONFIG_FILENAME = "vocab-v1.0.json"  # pykokoro 0.10 refuses to load v1.0 without it

# Internal marker used to flag narrator-structure boundaries (paragraph
# titles/headers, list items, and scripture references) in the text. It is
# inserted before normalization and split out again during synthesis, so it is
# NEVER passed to Kokoro (which would otherwise try to speak it).
_PAUSE_MARK = "\x02"

# SSMD constructs the old pykokoro rendered and the new one does not. Keeping
# the recognition here means a caller's pause is honoured instead of spelled
# out: a break becomes our own _PAUSE_MARK, and a wrapper keeps its content and
# loses its markup.
_SSMD_BREAK_RE = re.compile(r"\.\.\.(?:\d+(?:ms|s)|[nwcsp])")
_SSMD_ANNOTATION_RE = re.compile(r"\[([^\[\]]*)\]\{[^{}]*\}")
_SSMD_DIV_RE = re.compile(r"<div\b[^>]*>(.*?)</div>", re.DOTALL)


def _translate_ssmd(text: str) -> str:
    """Rewrite SSMD so pykokoro 0.10 speaks the words and not the markup.

    Break tokens become the same _PAUSE_MARK our structure beats use, so they
    are paid out as real silence. A say-as annotation keeps the value it wraps
    (our own number expansion then words it) and a voice-bound block keeps its
    content; only the markup is dropped, because the new API would otherwise
    read it aloud.
    """
    text = _SSMD_DIV_RE.sub(r"\1", text)
    text = _SSMD_ANNOTATION_RE.sub(r"\1", text)
    return _SSMD_BREAK_RE.sub(_PAUSE_MARK, text)

# Bible books (with cardinal prefixes like "1 Corinthians") used to expand
# scripture references into natural narration. Longest-first ordering so
# multi-word books match before their substrings ("Song of Solomon" before
# "Solomon"). Book number prefixes are mapped to ordinals at expansion time.
BIBLE_BOOKS = (
    "Genesis", "Exodus", "Leviticus", "Numbers", "Deuteronomy",
    "Joshua", "Judges", "Ruth", "1 Samuel", "2 Samuel",
    "1 Kings", "2 Kings", "1 Chronicles", "2 Chronicles", "Ezra",
    "Nehemiah", "Esther", "Job", "Psalm", "Psalms", "Proverbs",
    "Ecclesiastes", "Song of Solomon", "Song of Songs", "Isaiah", "Jeremiah", "Lamentations",
    "Ezekiel", "Daniel", "Hosea", "Joel", "Amos", "Obadiah", "Jonah",
    "Micah", "Nahum", "Habakkuk", "Zephaniah", "Haggai", "Zechariah", "Malachi",
    "Matthew", "Mark", "Luke", "John", "Acts", "Romans",
    "1 Corinthians", "2 Corinthians", "Galatians", "Ephesians", "Philippians",
    "Colossians", "1 Thessalonians", "2 Thessalonians", "1 Timothy", "2 Timothy",
    "Titus", "Philemon", "Hebrews", "James", "1 Peter", "2 Peter",
    "1 John", "2 John", "3 John", "Jude", "Revelation",
)
_BOOK_ORDINAL = {"1": "First", "2": "Second", "3": "Third"}
_ERA_WORDS = {
    "BC": "B.C.",
    "B.C": "B.C.",
    "B.C.": "B.C.",
    "AD": "A.D.",
    "A.D": "A.D.",
    "A.D.": "A.D.",
    "BCE": "B.C.",
    "CE": "A.D.",
}

_NUM_ONES = [
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
    "seventeen", "eighteen", "nineteen",
]
_NUM_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


_NUM = r"(\d+(?:\.\d+)?)"
#: A minus sign that starts a number, not a range ("10-15") or a word ("x-5").
_MINUS = r"(?:(?<![\w.)])(-|\u2212))?"
_TEMP_UNITS = {"F": "Fahrenheit", "C": "Celsius"}


def speak_units(text: str) -> str:
    """Spell units and symbols that follow a number the way a person says them.

    "72°F" was read as "72 F". Temperatures need a number before them: "grade F",
    "F sharp" and "Fahrenheit 451" are left alone. A minus sign counts only where a
    number starts ("-5°F"), never inside a range ("10-15°F").
    """

    def temp(m: re.Match[str]) -> str:
        sign = "minus " if m.group(1) else ""
        return f"{sign}{m.group(2)} degrees {_TEMP_UNITS[m.group(3).upper()]}"

    # 72°F, 72 °F, 72 degrees F, 72 deg F, 72F, 72 F (a lone F or C right after a number)
    text = re.sub(
        _MINUS + _NUM + r"\s?(?:°\s?|deg(?:rees?)?\.?\s|degrees\s)?([FC])(?![A-Za-z])",
        temp, text)
    # A bare degree sign after a number: 90° -> 90 degrees
    text = re.sub(_MINUS + _NUM + r"\s?°", lambda m: f"{'minus ' if m.group(1) else ''}{m.group(2)} degrees", text)
    text = re.sub(_NUM + r"\s?mph\b", r"\1 miles per hour", text, flags=re.IGNORECASE)
    text = re.sub(_NUM + r"\s?(?:km/h|kph)\b", r"\1 kilometers per hour", text, flags=re.IGNORECASE)
    text = re.sub(_NUM + r"\s?%", r"\1 percent", text)
    # 5'10" -> 5 feet 10 inches
    text = re.sub(r"(\d+)'\s?(\d+)(?:\"|'')", r"\1 feet \2 inches", text)
    return text


def _num_to_words(n: int) -> str:
    """Convert an integer (0-9999) into spoken English words."""
    if n < 0 or n > 9999:
        return str(n)
    if n < 20:
        return _NUM_ONES[n]
    if n < 100:
        t, o = divmod(n, 10)
        return _NUM_TENS[t] + (("-" + _NUM_ONES[o]) if o else "")
    if n < 1000:
        h, r = divmod(n, 100)
        return _NUM_ONES[h] + " hundred" + ((" " + _num_to_words(r)) if r else "")
    th, r = divmod(n, 1000)
    return _num_to_words(th) + " thousand" + ((" " + _num_to_words(r)) if r else "")


def _year_to_words(y: int) -> str:
    """Read a year naturally: 1995 -> 'nineteen ninety-five', 1400 -> 'fourteen hundred'."""
    if y < 100:
        return _num_to_words(y)
    if y < 1000:
        return _num_to_words(y)
    first, last = divmod(y, 100)
    if last == 0:
        return _num_to_words(first) + " hundred"
    if first < 10:
        return _num_to_words(y)
    return _num_to_words(first) + " " + _num_to_words(last)


class TTSEngine(Protocol):
    async def generate(self, text: str, voice: str | None = None, storybook: bool = False) -> bytes:
        ...
    def list_voices(self) -> list[str]:
        ...

class KokoroTTSEngine:
    """Local-first TTS using Kokoro-v1.0 (ONNX) via pykokoro. Includes Storybook Mode logic."""
    def __init__(self, model_path: str = "", voices_path: str = "", config_path: str = ""):
        if not model_path:
            model_path = os.path.join(MODELS_DIR, "kokoro-v1.0.onnx")
        if not voices_path:
            voices_path = os.path.join(MODELS_DIR, "voices-v1.0.bin")
        if not config_path:
            config_path = os.path.join(MODELS_DIR, KOKORO_CONFIG_FILENAME)
        self.model_path = model_path
        self.voices_path = voices_path
        self.config_path = config_path
        self._synth = None
        self._voice_manager = None

    def _ensure_loaded(self):
        if self._synth is None:
            # Checked before pykokoro is imported: a missing file is the
            # likelier fault on a server, and reporting "No module named
            # 'pykokoro'" for a missing vocabulary sends the operator to the
            # wrong problem.
            missing = [
                (label, path)
                for label, path in (
                    ("model", self.model_path),
                    ("voices", self.voices_path),
                    ("vocabulary", self.config_path),
                )
                if not os.path.exists(path)
            ]
            for label, path in missing:
                log.error(f"Kokoro {label} not found at {path}")
            if missing:
                # The vocabulary is the one the 0.10 API made mandatory, and the
                # one nobody expects to be missing, so say where it comes from
                # rather than only that it is absent.
                first = missing[0]
                hint = ""
                if first[0] == "vocabulary":
                    hint = (
                        f" ({KOKORO_CONFIG_FILENAME} ships with the Kokoro v1.0 "
                        "model files from the kokoro-onnx-models release)"
                    )
                raise FileNotFoundError(f"Kokoro {first[0]} missing: {first[1]}{hint}")

            from pykokoro import GenerationConfig, SynthesisConfig
            from pykokoro.synthesizer import KokoroSynthesizer

            config = SynthesisConfig(
                generation=GenerationConfig(lang="en", speed=1.0),
                model_path=self.model_path,
                voices_path=self.voices_path,
                model_config_path=self.config_path,
                cache_dir=os.path.join(os.path.expanduser("~"), ".cache", "pykokoro"),
                # Kokoro's window is 510 model tokens (roughly a thousand
                # characters). Without this, anything longer -- a whole chapter,
                # a podcast script, a storybook page -- is refused outright with
                # "split the request externally". With it, pykokoro splits on
                # sentences, then clauses, then words, packing each piece back
                # up to the limit, so a long passage is spoken instead of
                # rejected.
                long_text_split="sentence",
            )
            self._synth = KokoroSynthesizer(config)

    def list_voices(self) -> list[str]:
        """The voice styles the installed voice pack actually contains.

        Read from the pack rather than hardcoded: the pack ships 54 styles and
        a list written by hand drifts from the model the moment either changes.
        """
        if self._voice_manager is None:
            from pykokoro.voice_manager import VoiceManager

            if not os.path.exists(self.voices_path):
                log.error(f"Kokoro voices not found at {self.voices_path}")
                raise FileNotFoundError(f"Kokoro voices missing: {self.voices_path}")
            manager = VoiceManager()
            manager.load_voices(Path(self.voices_path))
            self._voice_manager = manager
        return list(self._voice_manager.get_voices())

    async def generate(self, text: str, voice: str | None = None, storybook: bool = False) -> bytes:
        self._ensure_loaded()

        if not voice:
            voice = _config.DEFAULT_TTS_VOICE or "af_heart"

        if storybook:
            return await self._generate_storybook(text, voice)

        text = _translate_ssmd(text)
        text = self._mark_structure_pauses(text)
        text = self._normalize_text(text)
        samples, sample_rate = await self._synthesize(text, voice)
        if len(samples) == 0:
            return b""
        return self._samples_to_bytes(samples, sample_rate)

    async def _synthesize(self, text: str, voice: str) -> tuple[np.ndarray, int]:
        """Synthesize text, paying out the structure beats as real silence.

        _PAUSE_MARK is not speech and pykokoro 0.10 has no markup for one, so
        the text is split on the marker, each piece is synthesized on its own,
        and PAUSE_STRUCTURE seconds of silence are spliced between the results.
        A marker with nothing after it is dropped rather than left as a gap at
        the end.
        """
        assert self._synth is not None
        chunks: list[np.ndarray] = []
        sample_rate = SAMPLE_RATE_HZ
        for piece in text.split(_PAUSE_MARK):
            if not piece.strip():
                continue
            segment = await asyncio.to_thread(
                self._synth.synthesize_text, piece, language="en", voice=voice
            )
            samples = np.asarray(segment.audio, dtype=np.float32)
            if len(samples) == 0:
                continue
            sample_rate = int(segment.sample_rate)
            if chunks:
                chunks.append(
                    np.zeros(int(PAUSE_STRUCTURE * sample_rate), dtype=np.float32)
                )
            chunks.append(samples)
        if not chunks:
            return np.array([], dtype=np.float32), SAMPLE_RATE_HZ
        return np.concatenate(chunks), sample_rate


    async def _generate_storybook(self, text: str, primary_voice: str) -> bytes:
        """Splits text into dialogue/narrative and switches voices."""
        # Storybook logic ported from Docket-TTS
        segments = self._segment_text(text)
        all_samples = []
        last_sample_rate = 24000

        for _i, (content, is_dialogue) in enumerate(segments):
            voice = primary_voice
            if is_dialogue:
                # Infer gender from preceding context (last 150 chars)
                context = text[:text.find(content)][-150:]
                gender = self._infer_speaker_gender(context)
                voice = "am_adam" if gender == "male" else "af_bella"

            normalized = self._normalize_text(content)
            if not normalized.strip():
                continue

            samples, last_sample_rate = await self._synthesize(normalized, voice)
            if len(samples) == 0:
                continue
            all_samples.append(samples)

        if not all_samples:
            return b""
        combined = np.concatenate(all_samples)
        return self._samples_to_bytes(combined, last_sample_rate)

    def _segment_text(self, text: str) -> list[tuple]:
        """Splits text into (content, is_dialogue) tuples."""
        parts = re.split(r'("[^"]+")', text)
        result = []
        for p in parts:
            if not p.strip():
                continue
            is_dialogue = p.startswith('"') and p.endswith('"')
            result.append((p.strip('"'), is_dialogue))
        return result

    def _infer_speaker_gender(self, context: str) -> str:
        """Simple heuristic to pick a voice based on pronouns/verbs."""
        context = context.lower()
        male_hints = ["he said", "he replied", "his voice", "the man", "himself"]
        female_hints = ["she said", "she replied", "her voice", "the woman", "herself"]

        m_count = sum(1 for h in male_hints if h in context)
        f_count = sum(1 for h in female_hints if h in context)

        return "male" if m_count > f_count else "female"

    def _normalize_text(self, text: str) -> str:
        """Normalization for high-quality TTS. Ported/expanded from Docket-TTS.

        Plain narrative text moves through unchanged, and scripture references /
        years / small numbers are expanded for natural speech. SSMD is handled
        before this runs (_translate_ssmd), so no markup survives to be mangled
        by the regex passes below.
        """
        # Common Abbreviations + Roman Numerals (Simple cases for chapters)
        abbr_map = {
            r"\bDr\.\b": "Doctor",
            r"\bMr\.\b": "Mister",
            r"\bMrs\.\b": "Missus",
            r"\bMs\.\b": "Miss",
            r"\bSt\.\b": "Saint",
            r"\bi\.e\.\b": "that is",
            r"\be\.g\.\b": "for example",
            r"\bJan\.\b": "January",
            r"\bFeb\.\b": "February",
            r"\bMar\.\b": "March",
            r"\bApr\.\b": "April",
            r"\bAug\.\b": "August",
            r"\bSep\.\b": "September",
            r"\bOct\.\b": "October",
            r"\bNov\.\b": "November",
            r"\bDec\.\b": "December",
            r"\bvs\.\b": "versus",
            r"\betc\.\b": "et cetera",
            r"\bapprox\.\b": "approximately",
            r"\bChapter I\b": "Chapter 1",
            r"\bChapter II\b": "Chapter 2",
            r"\bChapter III\b": "Chapter 3",
            r"\bChapter IV\b": "Chapter 4",
            r"\bChapter V\b": "Chapter 5",
            r"\bChapter VI\b": "Chapter 6",
            r"\bChapter VII\b": "Chapter 7",
            r"\bChapter VIII\b": "Chapter 8",
            r"\bChapter IX\b": "Chapter 9",
            r"\bChapter X\b": "Chapter 10",
        }
        for pattern, replacement in abbr_map.items():
            # Remove trailing \b because the period already acts as a boundary
            # and \b after a period won't match if followed by a space.
            pattern = pattern.rstrip(r"\b")
            text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)

        # Units and symbols after numbers, before numbers become words ("72°F").
        text = speak_units(text)

        # Scripture references, years, then remaining small numbers.
        text = self._expand_scripture_refs(text)
        text = self._expand_years(text)
        text = self._expand_small_numbers(text)

        return text

    def _mark_structure_pauses(self, text: str) -> str:
        """Insert narrator-structure pause markers around structural units.

        Runs on the RAW text (before normalization) so the original headings,
        list markup and references are still visible, then inserts _PAUSE_MARK
        so _synthesize can drop a slightly longer beat after:
          * paragraph headers / titles  (e.g. "Week 2: Scripture", "Chapter One.")
          * each item in an enumerated / bulleted list
          * a scripture reference (e.g. "(Luke 11:1b)")
        The marker survives normalization untouched and is stripped (never
        spoken) during synthesis.
        """
        # 1) Append a marker after every scripture reference (plus a closing
        #    paren if present), even inline: "Genesis 1:1 says, ..." reads as
        #    "Genesis chapter one, verse one [beat] says, ...".
        text = self._append_ref_markers(text)

        # 2) Line-based structure: titles/headers, enumerated+bulleted lists,
        #    and indented poetic/centered lines (e.g. the Lord's Prayer block).
        lines = text.split("\n")
        out: list[str] = []
        prev_stripped = ""
        for line in lines:
            stripped = line.strip()
            if not stripped:
                out.append(line)
                prev_stripped = ""
                continue

            is_title = (
                len(stripped) <= 80
                and (
                    re.match(r"^(Chapter|Week|Day|Part|Section|Lesson)\b", stripped, re.I)
                    or (
                        not re.search(r"[.!?]\s*$", stripped)
                        and (not prev_stripped and len(stripped) <= 60)
                    )
                )
            )
            is_list_item = bool(re.match(r"^\s*(?:\d{1,3}[.)]\s|[-\u2022*]\s)", stripped))
            is_poem_line = bool(
                not is_title
                and not is_list_item
                and line.startswith((" ", "\t"))
                and len(stripped) <= 60
                and not re.search(r"[.!?]\s*$", stripped)
            )

            if is_title or is_list_item or is_poem_line:
                out.append(line + _PAUSE_MARK)
                prev_stripped = stripped
                continue

            out.append(line)
            prev_stripped = stripped

        return "\n".join(out)

    def _append_ref_markers(self, text: str) -> str:
        """Append _PAUSE_MARK after each scripture reference occurrence."""
        ref_re = self._scripture_ref_re()
        pieces: list[str] = []
        last = 0
        for m in ref_re.finditer(text):
            pieces.append(text[last:m.end()])
            last = m.end()
            # Fold a closing parenthesis into the marked unit so we never leave
            # a bare ")" fragment behind for Kokoro to synthesize.
            if last < len(text) and text[last] == ")":
                pieces.append(text[last])
                last += 1
            pieces.append(_PAUSE_MARK)
        pieces.append(text[last:])
        return "".join(pieces)

    def _scripture_ref_re(self) -> "re.Pattern[str]":
        books = "|".join(sorted(BIBLE_BOOKS, key=len, reverse=True))
        return re.compile(
            rf"\b({books})\s+(\d{{1,3}})"
            rf"(?::(\d{{1,3}})(?:[-\u2013\u2014](\d{{1,3}}))?([a-zA-Z]?))?"
        )

    def _expand_scripture_refs(self, text: str) -> str:
        """Expand Bible references so they read naturally aloud.

        Examples:
          John 3:16            -> John chapter 3, verse 16
          John 3:16-17         -> John chapter 3, verses 16 through 17
          2 Timothy 3:16-17    -> Second Timothy chapter 3, verses 16 through 17
          Psalm 139            -> Psalm chapter 139
          Luke 11:1b           -> Luke chapter 11, verse 1
        """
        pattern = self._scripture_ref_re()

        def _repl(m: re.Match) -> str:
            book = m.group(1)
            chapter = m.group(2)
            verse = m.group(3)
            verse_end = m.group(4)

            parts = book.split(" ", 1)
            if parts[0].isdigit():
                book = _BOOK_ORDINAL.get(parts[0], parts[0]) + (" " + parts[1] if len(parts) > 1 else "")

            ch = _num_to_words(int(chapter))
            if verse:
                v = _num_to_words(int(verse))
                if verse_end:
                    ve = _num_to_words(int(verse_end))
                    return f"{book} chapter {ch}, verses {v} through {ve}"
                return f"{book} chapter {ch}, verse {v}"
            return f"{book} chapter {ch}"

        return pattern.sub(_repl, text)

    def _expand_years(self, text: str) -> str:
        """Read years and BC/AD/CE eras naturally: '1400 BC' -> 'fourteen hundred B.C.'."""
        # Era-suffixed years first (BC/AD/BCE/CE with optional dots).
        text = re.sub(
            r"\b(\d{1,4})\s*(B\.?\s?C\.?|A\.?\s?D\.?|BCE?|CE)\b",
            lambda m: f"{_year_to_words(int(m.group(1)))} {_ERA_WORDS.get(m.group(2).upper(), m.group(2).upper())}",
            text,
            flags=re.IGNORECASE,
        )
        # Standalone 4-digit years (1000-2999), not part of a larger number.
        text = re.sub(
            r"(?<!\d)(1\d{3}|20\d{2})(?!\d)",
            lambda m: _year_to_words(int(m.group(1))),
            text,
        )
        # Era words end in a dot ("B.C."), so "100 AD." would produce "A.D..".
        # Collapse the doubled period (but never touch an ellipsis).
        text = re.sub(r"(?<!\.)\.(\.)(?!\.)", ".", text)
        return text

    def _expand_small_numbers(self, text: str) -> str:
        """Convert standalone small integers to words so counts read naturally."""
        return re.sub(
            r"(?<![\w:./-])(\d{1,3})(?![\w:./-])",
            lambda m: _num_to_words(int(m.group(1))),
            text,
        )

    def _samples_to_bytes(self, samples: np.ndarray, sample_rate: int) -> bytes:
        import io

        import soundfile as sf  # pyright: ignore[reportMissingImports]
        buffer = io.BytesIO()
        sf.write(buffer, samples, sample_rate, format='WAV')
        return buffer.getvalue()

# Factory to get the current engine
_ENGINE: KokoroTTSEngine | None = None

_SYNTH_LOCK = asyncio.Lock()


def get_tts_engine() -> TTSEngine:
    """The engine for this process, built once.

    Constructing a KokoroTTSEngine is free -- it loads nothing -- but its
    first synthesis builds a fresh ONNX session for a 325 MB model. Measured
    on the deployment host: a new engine spends 3-4s before it makes a sound
    with the model warm in the page cache and about 9s with it cold, while
    one that has already spoken synthesizes further passages in under 2s and
    repeats a passage it has spoken instantly. The reader narrates a passage
    at a time, so without this that load would be paid again for every
    passage, and the synthesizer's own in-memory cache would start empty
    every time.
    """
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = KokoroTTSEngine()
    return _ENGINE


async def text_to_speech(text: str, voice: str | None = None, storybook: bool = False) -> bytes:
    """Helper to generate audio bytes from text.

    Synthesis is CPU-bound, so two calls in flight cannot finish sooner than
    two calls one after another -- and the ONNX session behind the engine is
    not documented as safe to drive from several threads at once. The lock
    makes the queue explicit rather than leaving it to chance.
    """
    if not storybook:
        # Every caller that speaks here gets plain spoken sentences: the engine never hears
        # Markdown, links or symbols outside what it can voice. (A storybook narrates its own way.)
        text = plain_speech(text)
    engine = get_tts_engine()
    chosen = voice or _config.DEFAULT_TTS_VOICE
    if piper_tts.is_piper_voice(chosen):
        if not storybook:
            # Our pause marks and SSMD are not Piper's: a break becomes a comma, and numbers
            # and scripture are worded the same way they are for Kokoro. alpaca speaks it
            # when it is set (every voice goes there); the Piper here is the fallback.
            spoken = engine._normalize_text(_translate_ssmd(text).replace(_PAUSE_MARK, ", "))
            if speech_server():
                audio = await _speak_on_alpaca(spoken, str(chosen))
                if audio:
                    return audio
            return await piper_tts.synthesize(spoken, str(chosen))
        # A storybook casts several Kokoro voices; with a Piper default it narrates in Kokoro's.
        voice = KOKORO_FALLBACK_NARRATOR
    if speech_server() and not storybook:
        spoken = await _kokoro_on_gpu(engine, text, chosen or "af_heart")
        if spoken:
            return spoken
    async with _SYNTH_LOCK:
        return await engine.generate(text, voice, storybook=storybook)


async def _kokoro_on_gpu(engine, text: str, voice: str) -> bytes | None:
    """``text`` spoken by Kokoro on alpaca's graphics card, or None (with a warning) when it cannot."""
    prepared = engine._normalize_text(engine._mark_structure_pauses(_translate_ssmd(text)))
    if len(prepared) > GPU_MAX_CHARS:
        return None
    # Our structure beats are paragraph breaks there, paid out as the same silence.
    return await _speak_on_alpaca(prepared.replace(_PAUSE_MARK, "\n\n"), voice, paragraph_pause_s=PAUSE_STRUCTURE)


async def _speak_on_alpaca(text: str, voice: str, **extra) -> bytes | None:
    """``text`` (already worded for speech) spoken by alpaca's audio server in ``voice``
    (Kokoro, a blend or ``piper:<name>``), or None (with a warning) when it cannot."""
    import base64

    import aiohttp

    if len(text) > GPU_MAX_CHARS:
        return None
    SPEECH_HEALTH.set_url(speech_server())
    if SPEECH_HEALTH.is_down():
        log.error("[tts] alpaca's audio server is down; speaking here once", exc_info=False)
        return None
    body = {"text": text, "voice": voice, "normalize": False, **extra}
    timeout = aiohttp.ClientTimeout(total=GPU_TIMEOUT_S, sock_connect=SPEECH_HEALTH.settings.connect_timeout)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as client, \
                client.post(f"{speech_server()}/api/tts", json=body) as resp:
            data = await resp.json(content_type=None)
            status = resp.status
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        if SPEECH_HEALTH.record_failure(exc):
            return None  # logged once by the breaker; this and later replies are spoken here
        log.warning("[tts] alpaca's audio server did not speak (%s); speaking here", exc or type(exc).__name__)
        return None
    SPEECH_HEALTH.record_success()
    audio = data.get("audio_b64") if isinstance(data, dict) else None
    if status != 200 or not audio:
        detail = data.get("error") if isinstance(data, dict) else data
        log.warning("[tts] alpaca's audio server refused (%s: %s); speaking here", status, detail)
        return None
    return base64.b64decode(audio)


def featured_voices(voices: list[str]) -> list[dict[str, str]]:
    """The named presets, then every Piper voice (Piper is a different engine, so each is worth a name)."""
    out = [{"id": v, "name": name} for v, name in FEATURED_VOICES.items()]
    out += [{"id": v, "name": f"{piper_tts.voice_name(v)} (Piper)"} for v in voices if piper_tts.is_piper_voice(v)]
    return out


async def list_voices() -> list[str]:
    """Every voice Jarvis can speak with: Kokoro's, then Piper's (``piper:<name>``) when it is set up."""
    voices = list(get_tts_engine().list_voices())
    if piper_tts.SERVER:
        try:
            voices.extend(await piper_tts.list_voices())
        except piper_tts.PiperError as exc:
            log.warning("[tts] Piper voices not listed: %s", exc)
    return voices

