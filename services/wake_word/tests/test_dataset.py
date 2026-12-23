"""Tests for dataset preparation module."""

from __future__ import annotations

import json
import tarfile
from pathlib import Path

import pytest

from services.wake_word.dataset import (
    ClipInfo,
    DatasetConfig,
    MockTTSProvider,
    _file_hash,
    _split_deterministic,
    _write_silence_wav,
    get_tts_provider,
    load_export,
    prepare_dataset,
)


class TestExportLoading:
    """Tests for loading wake_voice export."""

    def create_mock_export(self, tmpdir: Path) -> Path:
        """Create a mock wake_voice export tar.gz."""
        export_dir = tmpdir / "export_root"
        export_dir.mkdir()

        # hey_jarvis positives
        person_dir = export_dir / "hey_jarvis" / "alice" / "normal"
        person_dir.mkdir(parents=True)
        for i in range(3):
            wav = person_dir / f"20260101T120000{i}Zabc123.wav"
            _write_silence_wav(wav, 2.0)
            sidecar = person_dir / f"20260101T120000{i}Zabc123.json"
            sidecar.write_text(json.dumps({
                "person": "alice",
                "label": "positive",
                "style": "normal",
                "room": "living_room",
                "device": "echo_1",
                "source": "recorder",
                "created_at": "2026-01-01T12:00:00Z",
                "seconds": 2.0,
            }))

        # positive_phone
        phone_dir = export_dir / "positive_phone"
        phone_dir.mkdir()
        wav = phone_dir / "alice-20260101T120000Zdef456.wav"
        _write_silence_wav(wav, 3.0)
        sidecar = phone_dir / "alice-20260101T120000Zdef456.json"
        sidecar.write_text(json.dumps({
            "person": "alice",
            "label": "positive",
            "style": "positive_phone",
            "room": "",
            "device": "phone",
            "source": "phone",
            "created_at": "2026-01-01T12:00:00Z",
            "seconds": 3.0,
        }))

        # negative_household
        neg_dir = export_dir / "negative_household"
        neg_dir.mkdir()
        wav = neg_dir / "household-20260101T120000Zghi789.wav"
        _write_silence_wav(wav, 2.0)
        sidecar = neg_dir / "household-20260101T120000Zghi789.json"
        sidecar.write_text(json.dumps({
            "person": "household",
            "label": "negative",
            "style": "household",
            "room": "kitchen",
            "device": "recorder",
            "source": "recorder",
            "created_at": "2026-01-01T12:00:00Z",
            "seconds": 2.0,
        }))

        # Create tar.gz
        tar_path = tmpdir / "wake_voice.tar.gz"
        with tarfile.open(tar_path, "w:gz") as tar:
            tar.add(export_dir, arcname=".")

        return tar_path

    def test_load_export_tar_gz(self, tmp_path: Path):
        """Test loading export from tar.gz."""
        tar_path = self.create_mock_export(tmp_path)
        clips = load_export(str(tar_path))

        assert len(clips) == 5  # 3 hey_jarvis + 1 phone + 1 household
        positive_clips = [c for c in clips if c.label == "positive"]
        negative_clips = [c for c in clips if c.label == "negative"]
        assert len(positive_clips) == 4
        assert len(negative_clips) == 1

        # Check hey_jarvis clips
        hey_jarvis = [c for c in clips if c.style in ("normal", "quiet", "excited", "far", "natural")]
        assert len(hey_jarvis) == 3
        assert all(c.person == "alice" for c in hey_jarvis)

        # Check phone positive
        phone = [c for c in clips if c.style == "positive_phone"]
        assert len(phone) == 1
        assert phone[0].person == "alice"

        # Check household negative
        household = [c for c in clips if c.style == "household"]
        assert len(household) == 1
        assert household[0].person == "household"

    def test_load_export_directory(self, tmp_path: Path):
        """Test loading export from directory."""
        tar_path = self.create_mock_export(tmp_path)
        # Extract to directory
        import tarfile
        extract_dir = tmp_path / "extracted"
        with tarfile.open(tar_path, "r:gz") as tar:
            tar.extractall(extract_dir)

        clips = load_export(str(extract_dir))
        assert len(clips) == 5


class TestDatasetPreparation:
    """Tests for dataset preparation pipeline."""

    def create_mock_dataset_export(self, tmpdir: Path) -> Path:
        """Create a mock export for dataset preparation."""
        export_dir = tmpdir / "export_root"
        export_dir.mkdir()

        # Multiple people, styles
        for person in ["alice", "bob"]:
            for style in ["normal", "quiet", "excited"]:
                style_dir = export_dir / "hey_jarvis" / person / style
                style_dir.mkdir(parents=True)
                for i in range(2):
                    wav = style_dir / f"20260101T120000{i}Zabc123.wav"
                    _write_silence_wav(wav, 2.0)
                    sidecar = style_dir / f"20260101T120000{i}Zabc123.json"
                    sidecar.write_text(json.dumps({
                        "person": person,
                        "label": "positive",
                        "style": style,
                        "room": "living_room",
                        "device": "echo_1",
                        "source": "recorder",
                        "created_at": f"2026-01-01T12:00:0{i}Z",
                        "seconds": 2.0,
                    }))

        # Negative household - multiple dates to create more groups for splitting
        neg_dir = export_dir / "negative_household"
        neg_dir.mkdir()
        for day in ["2026-01-01", "2026-01-02", "2026-01-03"]:
            for i in range(2):
                wav = neg_dir / f"household-{day}T120000{i}Zdef456.wav"
                _write_silence_wav(wav, 2.0)
                sidecar = neg_dir / f"household-{day}T120000{i}Zdef456.json"
                sidecar.write_text(json.dumps({
                    "person": "household",
                    "label": "negative",
                    "style": "household",
                    "room": "kitchen",
                    "device": "recorder",
                    "source": "recorder",
                    "created_at": f"{day}T12:00:0{i}Z",
                    "seconds": 2.0,
                }))

        # Negative speech (post-wake commands) - should be treated as negative
        neg_speech_dir = export_dir / "hey_jarvis" / "alice" / "negative_speech"
        neg_speech_dir.mkdir(parents=True)
        for day in ["2026-01-01", "2026-01-02"]:
            for i in range(1):
                wav = neg_speech_dir / f"{day}T120000{i}Zghi789.wav"
                _write_silence_wav(wav, 2.0)
                sidecar = neg_speech_dir / f"{day}T120000{i}Zghi789.json"
                sidecar.write_text(json.dumps({
                    "person": "alice",
                    "label": "negative",
                    "style": "negative_speech",
                    "room": "living_room",
                    "device": "echo_1",
                    "source": "satellite",
                    "created_at": f"{day}T12:00:0{i}Z",
                    "seconds": 2.0,
                }))

        tar_path = tmpdir / "wake_voice.tar.gz"
        with tarfile.open(tar_path, "w:gz") as tar:
            tar.add(export_dir, arcname=".")

        return tar_path

    def test_prepare_dataset_basic(self, tmp_path: Path):
        """Test basic dataset preparation."""
        export_path = self.create_mock_dataset_export(tmp_path)
        output_dir = tmp_path / "dataset_out"

        cfg = DatasetConfig(
            export_path=str(export_path),
            output_dir=str(output_dir),
            include_synthetic=False,
            negative_sources=["household"],
            dry_run=True,
            seed=42,
        )

        result = prepare_dataset(cfg)

        assert result.output_dir == str(output_dir)
        assert Path(result.manifest_path).exists()
        assert "total_clips" in result.summary
        assert result.summary["positives"] == 12  # 2 people * 3 styles * 2 clips
        assert result.summary["negatives"] == 8  # 6 household (3 days * 2) + 2 negative_speech (2 days)

        # Check splits exist
        for split in ["train", "val", "test"]:
            split_dir = output_dir / split
            assert split_dir.exists()
            manifest = json.loads((split_dir / "manifest.json").read_text())
            assert "counts" in manifest
            assert manifest["counts"]["positive"] > 0
            # Note: with small number of negative groups, some splits may have 0 negatives
            # This is expected behavior for deterministic splitting

    def test_prepare_dataset_with_synthetic(self, tmp_path: Path):
        """Test dataset preparation with synthetic positives."""
        export_path = self.create_mock_dataset_export(tmp_path)
        output_dir = tmp_path / "dataset_out"

        cfg = DatasetConfig(
            export_path=str(export_path),
            output_dir=str(output_dir),
            include_synthetic=True,
            tts_provider="mock",
            synthetic_count=10,
            negative_sources=["household"],
            dry_run=True,
            seed=42,
        )

        result = prepare_dataset(cfg)

        assert result.summary["synthetic"] == 10
        assert result.summary["positives"] == 22  # 12 real + 10 synthetic

    def test_prepare_dataset_splits_deterministic(self, tmp_path: Path):
        """Test that splits are deterministic with same seed."""
        export_path = self.create_mock_dataset_export(tmp_path)

        cfg1 = DatasetConfig(
            export_path=str(export_path),
            output_dir=str(tmp_path / "out1"),
            negative_sources=["household"],
            dry_run=True,
            seed=42,
        )
        cfg2 = DatasetConfig(
            export_path=str(export_path),
            output_dir=str(tmp_path / "out2"),
            negative_sources=["household"],
            dry_run=True,
            seed=42,
        )

        result1 = prepare_dataset(cfg1)
        result2 = prepare_dataset(cfg2)

        # Compare split manifests
        for split in ["train", "val", "test"]:
            m1 = json.loads((Path(result1.output_dir) / split / "manifest.json").read_text())
            m2 = json.loads((Path(result2.output_dir) / split / "manifest.json").read_text())
            assert m1["counts"] == m2["counts"]

    def test_prepare_dataset_different_seeds_different_splits(self, tmp_path: Path):
        """Test that different seeds produce different splits."""
        export_path = self.create_mock_dataset_export(tmp_path)

        cfg1 = DatasetConfig(
            export_path=str(export_path),
            output_dir=str(tmp_path / "out1"),
            negative_sources=["household"],
            dry_run=True,
            seed=42,
        )
        cfg2 = DatasetConfig(
            export_path=str(export_path),
            output_dir=str(tmp_path / "out2"),
            negative_sources=["household"],
            dry_run=True,
            seed=123,
        )

        result1 = prepare_dataset(cfg1)
        result2 = prepare_dataset(cfg2)

        # At least one split should differ
        different = False
        for split in ["train", "val", "test"]:
            m1 = json.loads((Path(result1.output_dir) / split / "manifest.json").read_text())
            m2 = json.loads((Path(result2.output_dir) / split / "manifest.json").read_text())
            if m1["counts"] != m2["counts"]:
                different = True
                break
        assert different

    def test_prepare_dataset_no_positives_fails(self, tmp_path: Path):
        """Test that preparation fails with no positives."""
        export_dir = tmp_path / "export_root"
        export_dir.mkdir()
        neg_dir = export_dir / "negative_household"
        neg_dir.mkdir()
        wav = neg_dir / "household-001.wav"
        _write_silence_wav(wav, 2.0)

        tar_path = tmp_path / "wake_voice.tar.gz"
        with tarfile.open(tar_path, "w:gz") as tar:
            tar.add(export_dir, arcname=".")

        cfg = DatasetConfig(
            export_path=str(tar_path),
            output_dir=str(tmp_path / "out"),
            dry_run=True,
        )

        with pytest.raises(ValueError, match="No positive clips found"):
            prepare_dataset(cfg)

    def test_negative_speech_never_positive(self, tmp_path: Path):
        """Test that negative_speech clips are never treated as positives."""
        export_path = self.create_mock_dataset_export(tmp_path)
        output_dir = tmp_path / "dataset_out"

        cfg = DatasetConfig(
            export_path=str(export_path),
            output_dir=str(output_dir),
            negative_sources=["household"],
            dry_run=True,
        )

        result = prepare_dataset(cfg)

        # Check manifest clip_index for negative_speech labels
        import yaml
        manifest = yaml.safe_load(Path(result.manifest_path).read_text())
        neg_speech_clips = [c for c in manifest["clip_index"] if c.get("style") == "negative_speech"]
        assert len(neg_speech_clips) == 2
        for clip in neg_speech_clips:
            assert clip["label"] == "negative"


class TestDeterministicSplit:
    """Tests for deterministic splitting logic."""

    def test_split_by_person_style_date(self):
        """Test that split groups by person+style+date."""
        clips = []
        for person in ["alice", "bob"]:
            for style in ["normal", "quiet"]:
                for day in ["2026-01-01", "2026-01-02"]:
                    for i in range(2):
                        wav = Path(f"/tmp/{person}_{style}_{day}_{i}.wav")
                        clips.append(ClipInfo(
                            path=wav,
                            person=person,
                            label="positive",
                            style=style,
                            filename=wav.name,
                            created_at=f"{day}T12:00:00Z",
                            seconds=2.0,
                        ))

        # 2 people * 2 styles * 2 days = 8 groups, 2 clips each = 16 clips
        splits = _split_deterministic(clips, 0.5, 0.25, 0.25, seed=42)

        # Each group should be entirely in one split
        all_split_clips = splits["train"] + splits["val"] + splits["test"]
        assert len(all_split_clips) == 16

        # Check no group is split across splits
        group_keys = {}
        for clip in all_split_clips:
            key = f"{clip.person}|{clip.style}|{clip.created_at[:10]}"
            group_keys.setdefault(key, []).append(clip)

        for key, group in group_keys.items():
            split_labels = set()
            for clip in group:
                for split_name, split_clips in splits.items():
                    if clip in split_clips:
                        split_labels.add(split_name)
            assert len(split_labels) == 1, f"Group {key} split across {split_labels}"


class TestUtilities:
    """Tests for utility functions."""

    def test_write_silence_wav(self, tmp_path: Path):
        """Test writing silence WAV."""
        wav_path = tmp_path / "silence.wav"
        _write_silence_wav(wav_path, 1.0)

        assert wav_path.exists()
        data = wav_path.read_bytes()
        assert data[:4] == b"RIFF"
        assert data[8:12] == b"WAVE"
        assert data[4:8] == (36 + 32000).to_bytes(4, "little")  # 16000 samples * 2 bytes

    def test_file_hash(self, tmp_path: Path):
        """Test file hash computation."""
        wav_path = tmp_path / "test.wav"
        _write_silence_wav(wav_path, 1.0)

        hash1 = _file_hash(wav_path)
        hash2 = _file_hash(wav_path)
        assert hash1 == hash2
        assert len(hash1) == 64  # SHA256 hex

    @pytest.mark.asyncio
    async def test_mock_tts_provider(self):
        """Test mock TTS provider."""
        provider = MockTTSProvider()
        voices = await provider.get_voices()
        assert voices == ["mock_voice_1", "mock_voice_2"]

    def test_get_tts_provider_mock(self):
        """Test factory returns mock provider."""
        provider = get_tts_provider("mock", "http://localhost")
        assert isinstance(provider, MockTTSProvider)

    def test_get_tts_provider_unknown_fails(self):
        """Test factory fails for unknown provider."""
        with pytest.raises(NotImplementedError):
            get_tts_provider("unknown", "http://localhost")


class TestManifest:
    """Tests for dataset manifest."""

    def create_mock_dataset_export(self, tmpdir: Path) -> Path:
        """Create a mock export for dataset preparation (copied from TestDatasetPreparation)."""
        import tarfile
        export_dir = tmpdir / "export_root"
        export_dir.mkdir()

        for person in ["alice", "bob"]:
            for style in ["normal", "quiet", "excited"]:
                style_dir = export_dir / "hey_jarvis" / person / style
                style_dir.mkdir(parents=True)
                for i in range(2):
                    wav = style_dir / f"20260101T120000{i}Zabc123.wav"
                    _write_silence_wav(wav, 2.0)
                    sidecar = style_dir / f"20260101T120000{i}Zabc123.json"
                    sidecar.write_text(json.dumps({
                        "person": person,
                        "label": "positive",
                        "style": style,
                        "room": "living_room",
                        "device": "echo_1",
                        "source": "recorder",
                        "created_at": f"2026-01-01T12:00:0{i}Z",
                        "seconds": 2.0,
                    }))

        # Negative household - multiple dates to create more groups for splitting
        neg_dir = export_dir / "negative_household"
        neg_dir.mkdir()
        for day in ["2026-01-01", "2026-01-02", "2026-01-03"]:
            for i in range(2):
                wav = neg_dir / f"household-{day}T120000{i}Zdef456.wav"
                _write_silence_wav(wav, 2.0)
                sidecar = neg_dir / f"household-{day}T120000{i}Zdef456.json"
                sidecar.write_text(json.dumps({
                    "person": "household",
                    "label": "negative",
                    "style": "household",
                    "room": "kitchen",
                    "device": "recorder",
                    "source": "recorder",
                    "created_at": f"{day}T12:00:0{i}Z",
                    "seconds": 2.0,
                }))

        # Negative speech (post-wake commands) - should be treated as negative
        neg_speech_dir = export_dir / "hey_jarvis" / "alice" / "negative_speech"
        neg_speech_dir.mkdir(parents=True)
        for day in ["2026-01-01", "2026-01-02"]:
            for i in range(1):
                wav = neg_speech_dir / f"{day}T120000{i}Zghi789.wav"
                _write_silence_wav(wav, 2.0)
                sidecar = neg_speech_dir / f"{day}T120000{i}Zghi789.json"
                sidecar.write_text(json.dumps({
                    "person": "alice",
                    "label": "negative",
                    "style": "negative_speech",
                    "room": "living_room",
                    "device": "echo_1",
                    "source": "satellite",
                    "created_at": f"{day}T12:00:0{i}Z",
                    "seconds": 2.0,
                }))

        tar_path = tmpdir / "wake_voice.tar.gz"
        with tarfile.open(tar_path, "w:gz") as tar:
            tar.add(export_dir, arcname=".")

        return tar_path

    def test_manifest_structure(self, tmp_path: Path):
        """Test that manifest has all required fields."""
        export_path = self.create_mock_dataset_export(tmp_path)
        output_dir = tmp_path / "dataset_out"

        cfg = DatasetConfig(
            export_path=str(export_path),
            output_dir=str(output_dir),
            negative_sources=["household"],
            dry_run=True,
        )

        result = prepare_dataset(cfg)
        import yaml
        manifest = yaml.safe_load(Path(result.manifest_path).read_text())

        assert manifest["format"] == "jarvis-wake-dataset"
        assert manifest["version"] == 1
        assert "config" in manifest
        assert "counts" in manifest
        assert "splits" in manifest
        assert "clip_index" in manifest
        assert "hashes" in manifest

        # Check config preserved
        assert manifest["config"]["seed"] == 42
        assert manifest["config"]["dry_run"] is True

        # Check counts (12 hey_jarvis positives + 6 household negatives + 2 negative_speech = 20 total)
        assert manifest["counts"]["total"] == 20  # 12 pos + 8 neg
        assert manifest["counts"]["positive"] == 12
        assert manifest["counts"]["negative"] == 8
        # The manifest counts must agree with the summary (both over the merged clip set).
        assert manifest["counts"]["total"] == result.summary["total_clips"]

    def test_manifest_counts_include_microwakeword_negatives(self, tmp_path: Path):
        """With the microwakeword source enabled, dry-run mock negatives are in the manifest."""
        export_path = self.create_mock_dataset_export(tmp_path)
        output_dir = tmp_path / "dataset_out_mw"

        cfg = DatasetConfig(
            export_path=str(export_path),
            output_dir=str(output_dir),
            negative_sources=["household", "microwakeword"],
            dry_run=True,
        )
        result = prepare_dataset(cfg)
        import yaml
        manifest = yaml.safe_load(Path(result.manifest_path).read_text())

        assert manifest["counts"]["microwakeword_negatives"] == 500
        assert manifest["counts"]["total"] == result.summary["total_clips"]
        assert result.summary["microwakeword_negatives"] == 500
        # 20 export clips + 500 dry-run mock negatives
        assert manifest["counts"]["total"] == 520


class TestThreePartHeyJarvisLayout:
    """Real wake_voice export layout: hey_jarvis/<person>/<file> (style in the sidecar)."""

    def create_flat_export(self, tmpdir: Path) -> Path:
        export_dir = tmpdir / "export_flat"
        person_dir = export_dir / "hey_jarvis" / "bob"
        person_dir.mkdir(parents=True)

        # Positive take: style comes from the sidecar
        wav = person_dir / "20260102T090000Zp1.wav"
        _write_silence_wav(wav, 2.0)
        (person_dir / "20260102T090000Zp1.json").write_text(json.dumps({
            "person": "bob", "label": "positive", "style": "quiet",
            "created_at": "2026-01-02T09:00:00Z", "seconds": 2.0,
        }))

        # negative_speech take (post-wake command): never positive
        wav = person_dir / "20260102T090100Zn1.wav"
        _write_silence_wav(wav, 2.0)
        (person_dir / "20260102T090100Zn1.json").write_text(json.dumps({
            "person": "bob", "label": "positive", "style": "negative_speech",
            "created_at": "2026-01-02T09:01:00Z", "seconds": 2.0,
        }))
        return export_dir

    def test_three_part_layout_style_from_sidecar(self, tmp_path: Path):
        clips = load_export(str(self.create_flat_export(tmp_path)))
        assert len(clips) == 2
        by_file = {c.filename: c for c in clips}
        pos = by_file["20260102T090000Zp1.wav"]
        neg = by_file["20260102T090100Zn1.wav"]
        assert pos.style == "quiet"
        assert pos.label == "positive"
        assert pos.person == "bob"
        # negative_speech style is a negative even though the sidecar says positive
        assert neg.style == "negative_speech"
        assert neg.label == "negative"

    def test_prepare_counts_match_three_part_layout(self, tmp_path: Path):
        export_path = str(self.create_flat_export(tmp_path))
        result = prepare_dataset(DatasetConfig(
            export_path=export_path, output_dir=str(tmp_path / "out"),
            negative_sources=["household"], dry_run=True))
        # 1 positive + 1 negative_speech, no dry-run household mocks
        assert result.summary["positives"] == 1
        assert result.summary["negatives"] == 1


class TestNearPhraseNegatives:
    """Near phrases sound like the wake word and must train as negatives."""

    def test_mock_near_phrases_generated(self, tmp_path: Path):
        cfg = DatasetConfig(
            export_path=str(_tiny_export(tmp_path)),
            output_dir=str(tmp_path / "out"),
            negative_sources=["household"],
            near_phrase_negatives=True,
            dry_run=False,
            tts_provider="mock",
        )
        result = prepare_dataset(cfg)
        assert result.summary["near_phrase_negatives"] == 15  # 5 phrases x 3 speeds
        near = [c for c in result.manifest.clip_index if c["style"] == "near_phrase"]
        assert len(near) == 15
        assert all(c["label"] == "negative" for c in near)
        texts = {c["filename"] for c in near}
        assert len(texts) == 15

    def test_disabled_near_phrases(self, tmp_path: Path):
        cfg = DatasetConfig(
            export_path=str(_tiny_export(tmp_path)),
            output_dir=str(tmp_path / "out"),
            negative_sources=["household"],
            near_phrase_negatives=False,
            dry_run=False,
            tts_provider="mock",
        )
        result = prepare_dataset(cfg)
        assert result.summary["near_phrase_negatives"] == 0


def _tiny_export(tmp_path: Path) -> Path:
    """A minimal export dir with one positive clip (for near-phrase tests)."""
    export_dir = tmp_path / "tiny_export"
    person_dir = export_dir / "hey_jarvis" / "cara"
    person_dir.mkdir(parents=True, exist_ok=True)
    wav = person_dir / "20260103T100000Zt1.wav"
    _write_silence_wav(wav, 2.0)
    (person_dir / "20260103T100000Zt1.json").write_text(json.dumps({
        "person": "cara", "label": "positive", "style": "normal",
        "created_at": "2026-01-03T10:00:00Z", "seconds": 2.0,
    }))
    return export_dir


class TestTTSProviders:
    """Provider factory and the alpaca audio-server provider."""

    def test_factory_returns_kokoro_and_piper(self):
        from services.wake_word.dataset import KokoroTTSProvider, PiperTTSProvider

        assert isinstance(get_tts_provider("kokoro", "http://gpu:8880"), KokoroTTSProvider)
        assert isinstance(get_tts_provider("piper", "http://gpu:8880"), PiperTTSProvider)
        with pytest.raises(NotImplementedError):
            get_tts_provider("unknown", "http://gpu:8880")

    def test_alpaca_provider_speaks_via_api_tts(self, tmp_path, monkeypatch):
        import base64

        import httpx

        from services.wake_word.dataset import AlpacaTTSProvider

        captured = {}

        async def fake_post(self, url, json=None, **kwargs):
            captured["url"] = url
            captured["body"] = json
            request = httpx.Request("POST", url)
            return httpx.Response(200, request=request, json={
                "audio_b64": base64.b64encode(b"RIFF-fake-wav-bytes").decode()})

        monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
        provider = AlpacaTTSProvider("http://gpu:8880/")
        import asyncio

        out = tmp_path / "clip.wav"
        asyncio.run(provider.generate("Hey Jarvis", "af_bella", 1.0, out))
        assert captured["url"] == "http://gpu:8880/api/tts"
        assert captured["body"]["voice"] == "af_bella"
        assert captured["body"]["text"] == "Hey Jarvis"
        assert captured["body"]["normalize"] is False
        assert captured["body"]["speed"] == 1.0
        assert out.read_bytes() == b"RIFF-fake-wav-bytes"

    def test_alpaca_provider_raises_on_error(self, tmp_path, monkeypatch):
        import httpx

        from services.wake_word.dataset import AlpacaTTSProvider

        async def fake_post(self, url, json=None, **kwargs):
            request = httpx.Request("POST", url)
            return httpx.Response(500, request=request, json={"error": "gpu busy"})

        monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
        provider = AlpacaTTSProvider("http://gpu:8880")
        import asyncio

        with pytest.raises(RuntimeError, match="gpu busy"):
            asyncio.run(provider.generate("Hey Jarvis", "af_bella", 1.0, tmp_path / "x.wav"))


class TestAudioHelpers:
    """Resampling, pitch/formant shifts and WAV round-trips."""

    def test_wav_round_trip_preserves_samples(self, tmp_path):
        import numpy as np

        from services.wake_word.dataset import _read_wav_samples, _write_pcm16_wav

        samples = np.sin(np.linspace(0, 2 * np.pi * 40, 16000)) * 0.5
        path = tmp_path / "rt.wav"
        _write_pcm16_wav(path, samples)
        rate, loaded = _read_wav_samples(path)
        assert rate == 16000
        assert loaded.shape == samples.shape
        assert np.max(np.abs(loaded - samples)) < 1e-3

    def test_resample_changes_rate_and_length(self):
        import numpy as np

        from services.wake_word.dataset import _resample

        samples = np.ones(24000)  # 1 s at 24 kHz
        out = _resample(samples, 24000, 16000)
        assert len(out) == 16000
        assert abs(out.mean() - 1.0) < 1e-9

    def test_pitch_shift_up_shortens_and_keeps_rate(self):
        import numpy as np

        from services.wake_word.dataset import _pitch_shift_resample

        samples = np.ones(16000)  # 1 s
        out = _pitch_shift_resample(samples, 6.0)  # factor 2^(6/12) ~= 1.414
        assert len(out) == round(16000 / 2 ** (6.0 / 12.0))
        assert abs(out.mean() - 1.0) < 1e-9
        # A resample by >1 shortens the clip: duration scales with pitch.

    def test_formant_shift_preserves_length_and_energy(self):
        import numpy as np

        from services.wake_word.dataset import _formant_shift

        samples = np.zeros(16000)
        # A 200 Hz-ish voiced waveform (formant-like spectral peaks)
        t = np.arange(16000) / 16000
        samples = 0.5 * np.sin(2 * np.pi * 200 * t) + 0.2 * np.sin(2 * np.pi * 800 * t)
        out = _formant_shift(samples, 1.2)
        assert out.shape == samples.shape
        assert np.isfinite(out).all()
        # Roughly constant energy (warping scales the spectrum by factor to keep power)
        assert 0.25 < float(np.sqrt(np.mean(out ** 2)) / np.sqrt(np.mean(samples ** 2))) < 4.0

    def test_render_tts_clip_with_mock_provider(self, tmp_path):
        import numpy as np

        from services.wake_word.dataset import _render_tts_clip, get_tts_provider

        provider = get_tts_provider("mock", "http://localhost")
        out = _render_tts_clip(provider, "Hey Jarvis", "mock_voice_1", 1.0, 6.0, 1.2)
        # Mock writes 2 s of 16 kHz silence; shifts keep the length at ~2 s / 1.414
        assert len(out) > 0
        assert np.max(np.abs(out)) <= 0.91  # peak-normalized to 0.9 (silence stays 0)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
