from pathlib import Path

from app.worker.diarization import PyannoteDiarizer


class FakeTurn:
    def __init__(self, start: float, end: float) -> None:
        self.start = start
        self.end = end


class FakeAnnotation:
    def itertracks(self, yield_label: bool = False):
        assert yield_label
        yield FakeTurn(0.0, 2.0), "track-1", "SPEAKER_B"
        yield FakeTurn(2.0, 4.0), "track-2", "SPEAKER_A"


class FakePipeline:
    def __call__(self, audio_path: str, **kwargs):
        assert audio_path.endswith("meeting.wav")
        return FakeAnnotation()


def test_diarization_aligns_whisper_segments_to_speaker_turns() -> None:
    diarizer = PyannoteDiarizer(
        model_name="test-model",
        hf_token="test-token",
    )
    diarizer._pipeline = FakePipeline()

    result = diarizer.diarize(
        Path("/tmp/meeting.wav"),
        [
            {"start": 0.2, "end": 1.4, "text": "Good morning"},
            {"start": 2.1, "end": 3.8, "text": "Hello"},
        ],
    )

    assert [speaker.speaker_id for speaker in result.speakers] == ["speaker_1", "speaker_2"]
    assert [segment.speaker_id for segment in result.segments] == ["speaker_1", "speaker_2"]
    assert result.segments[0].text == "Good morning"
    assert result.provider == "pyannote-audio"


class OverlappingAnnotation:
    def itertracks(self, yield_label: bool = False):
        assert yield_label
        yield FakeTurn(0.0, 2.0), "track-a", "SPEAKER_A"
        yield FakeTurn(1.0, 3.0), "track-b", "SPEAKER_B"


class OverlappingPipeline:
    def __call__(self, audio_path: str, **kwargs):
        return OverlappingAnnotation()


def test_diarization_uses_maximum_temporal_overlap_for_each_segment():
    diarizer = PyannoteDiarizer(model_name="test-model", hf_token="test-token")
    diarizer._pipeline = OverlappingPipeline()

    result = diarizer.diarize(
        Path("/tmp/meeting.wav"),
        [
            {"start": 0.5, "end": 1.5, "text": "Speaker A"},
            {"start": 1.5, "end": 2.5, "text": "Speaker B"},
        ],
    )

    assert [segment.speaker_id for segment in result.segments] == ["speaker_1", "speaker_2"]
    assert [speaker.speaker_id for speaker in result.speakers] == ["speaker_1", "speaker_2"]
