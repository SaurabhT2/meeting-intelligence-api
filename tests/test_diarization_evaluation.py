from pathlib import Path

from scripts.evaluate_diarization import read_rttm


def test_read_rttm_parses_speaker_turns_and_ignores_non_speaker_rows(tmp_path: Path):
    reference = tmp_path / "reference.rttm"
    reference.write_text(
        "SPEAKER sample 1 0.50 1.25 <NA> <NA> SPEAKER_00 <NA> <NA>\n"
        "SPEAKER sample 1 2.00 0.75 <NA> <NA> SPEAKER_01 <NA> <NA>\n"
        "END_OF_FILE sample\n",
        encoding="utf-8",
    )

    assert read_rttm(reference) == [
        ("sample", 0.5, 1.75, "SPEAKER_00"),
        ("sample", 2.0, 2.75, "SPEAKER_01"),
    ]
