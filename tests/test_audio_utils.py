from pathlib import Path

import pytest

from src.audio_utils import UnsupportedFileError, validate_input_file


def test_validate_input_file_accepts_raw_aac_live_chunk(tmp_path: Path) -> None:
    audio = tmp_path / "chunk.aac"
    audio.write_bytes(b"\xff\xf1\x00\x00\x00\x00\x00")
    validate_input_file(audio)


def test_validate_input_file_rejects_unknown_extension(tmp_path: Path) -> None:
    audio = tmp_path / "chunk.bin"
    audio.write_bytes(b"audio")
    with pytest.raises(UnsupportedFileError):
        validate_input_file(audio)
