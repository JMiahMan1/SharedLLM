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


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
