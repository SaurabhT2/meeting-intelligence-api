from pathlib import Path

import pytest

from scripts.evaluate_multilingual_asr import read_manifest, tokens, word_error_rate


def test_multilingual_tokenizer_preserves_devanagari_and_latin_words():
    assert tokens("नमस्ते world") == ["नमस्ते", "world"]


@pytest.mark.parametrize(
    ("reference", "hypothesis", "expected"),
    [
        ("hello world", "hello world", 0.0),
        ("hello world", "hello word", 0.5),
        ("नमस्ते दुनिया", "नमस्ते दुनिया", 0.0),
        ("नमस्ते world", "नमस्ते there", 0.5),
        ("", "", 0.0),
        ("", "extra", 1.0),
    ],
)
def test_word_error_rate_handles_english_hindi_and_hinglish(reference, hypothesis, expected):
    assert word_error_rate(reference, hypothesis) == expected


def test_read_manifest_resolves_relative_audio_and_normalizes_languages(tmp_path: Path):
    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"synthetic-test-audio-placeholder")
    manifest = tmp_path / "manifest.csv"
    manifest.write_text(
        "sample_id,audio_path,expected_language,reference_text\n"
        "hindi-1,sample.wav,HI|hi,नमस्ते दुनिया\n",
        encoding="utf-8",
    )

    rows = read_manifest(manifest)

    assert rows[0]["sample_id"] == "hindi-1"
    assert rows[0]["expected_languages"] == "hi"
    assert Path(rows[0]["resolved_audio_path"]) == audio.resolve()


def test_read_manifest_rejects_missing_columns(tmp_path: Path):
    manifest = tmp_path / "manifest.csv"
    manifest.write_text("audio_path,reference_text\na.wav,hello\n", encoding="utf-8")

    with pytest.raises(ValueError, match="expected_language"):
        read_manifest(manifest)


def test_read_manifest_rejects_missing_audio_before_model_load(tmp_path: Path):
    manifest = tmp_path / "manifest.csv"
    manifest.write_text(
        "audio_path,expected_language,reference_text\nmissing.wav,en,hello\n",
        encoding="utf-8",
    )

    with pytest.raises(FileNotFoundError, match="audio file not found"):
        read_manifest(manifest)


def test_read_manifest_rejects_empty_reference_text(tmp_path: Path):
    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"placeholder")
    manifest = tmp_path / "manifest.csv"
    manifest.write_text(
        "audio_path,expected_language,reference_text\nsample.wav,en,\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="reference_text"):
        read_manifest(manifest)


def test_manifest_covers_english_hindi_marathi_and_hinglish(tmp_path: Path):
    samples = [
        ("english", "en", "hello team"),
        ("hindi", "hi", "नमस्ते टीम"),
        ("marathi", "mr", "नमस्कार मंडळी"),
        ("hinglish", "en|hi", "kal meeting hai"),
    ]
    rows = ["sample_id,audio_path,expected_language,reference_text"]
    for sample_id, languages, reference in samples:
        audio = tmp_path / f"{sample_id}.wav"
        audio.write_bytes(b"manifest-validation-placeholder")
        rows.append(f"{sample_id},{audio.name},{languages},{reference}")
    manifest = tmp_path / "manifest.csv"
    manifest.write_text("\n".join(rows) + "\n", encoding="utf-8")

    result = read_manifest(manifest)

    assert [row["sample_id"] for row in result] == [
        "english", "hindi", "marathi", "hinglish"
    ]
    assert [row["expected_languages"] for row in result] == [
        "en", "hi", "mr", "en|hi"
    ]


def test_read_manifest_rejects_duplicate_sample_ids(tmp_path: Path):
    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"manifest-validation-placeholder")
    manifest = tmp_path / "manifest.csv"
    manifest.write_text(
        "sample_id,audio_path,expected_language,reference_text\n"
        "duplicate,sample.wav,en,hello\n"
        "duplicate,sample.wav,hi,नमस्ते\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate sample_id"):
        read_manifest(manifest)


def test_read_manifest_rejects_missing_expected_language(tmp_path: Path):
    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"manifest-validation-placeholder")
    manifest = tmp_path / "manifest.csv"
    manifest.write_text(
        "sample_id,audio_path,expected_language,reference_text\n"
        "english,sample.wav,,hello\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="expected_language is required"):
        read_manifest(manifest)
