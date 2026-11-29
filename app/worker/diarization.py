from collections import defaultdict
from pathlib import Path
from typing import Any

from app.schemas.meeting_notes import DiarizationResult, Speaker, TranscriptSegment
from app.worker.processor import ProcessingError


class PyannoteDiarizer:
    """Optional local speaker diarization using a gated pyannote.audio model."""

    provider_id = "pyannote-audio"

    def __init__(
        self,
        model_name: str,
        hf_token: str,
        device: str = "cpu",
        min_speakers: int | None = None,
        max_speakers: int | None = None,
    ) -> None:
        if not hf_token:
            raise ValueError("A Hugging Face token is required for the pyannote model.")
        self.model_name = model_name
        self.hf_token = hf_token
        self.device = device
        self.min_speakers = min_speakers
        self.max_speakers = max_speakers
        self._pipeline: Any | None = None

    def _get_pipeline(self) -> Any:
        if self._pipeline is None:
            try:
                import torch
                from pyannote.audio import Pipeline
            except ImportError as exc:
                raise ProcessingError("PYANNOTE_NOT_INSTALLED") from exc
            try:
                self._pipeline = Pipeline.from_pretrained(
                    self.model_name,
                    use_auth_token=self.hf_token,
                )
                self._pipeline.to(torch.device(self.device))
            except Exception as exc:
                raise ProcessingError("DIARIZATION_MODEL_INITIALIZATION_FAILED") from exc
        return self._pipeline

    def diarize(
        self,
        audio_path: Path,
        segments: list[dict[str, Any]],
    ) -> DiarizationResult:
        try:
            options: dict[str, int] = {}
            if self.min_speakers is not None:
                options["min_speakers"] = self.min_speakers
            if self.max_speakers is not None:
                options["max_speakers"] = self.max_speakers
            output = self._get_pipeline()(str(audio_path), **options)
            annotation = getattr(output, "speaker_diarization", output)
            turns: list[tuple[float, float, str]] = []
            first_seen: dict[str, float] = {}
            duration_by_speaker: dict[str, float] = defaultdict(float)
            for turn, _, raw_speaker in annotation.itertracks(yield_label=True):
                start, end = float(turn.start), float(turn.end)
                raw = str(raw_speaker)
                turns.append((start, end, raw))
                first_seen[raw] = min(first_seen.get(raw, start), start)
                duration_by_speaker[raw] += max(0.0, end - start)

            ordered = sorted(first_seen, key=first_seen.get)
            speaker_ids = {raw: f"speaker_{index + 1}" for index, raw in enumerate(ordered)}
            enriched: list[TranscriptSegment] = []
            for item in segments:
                start, end = float(item["start"]), float(item["end"])
                overlaps: dict[str, float] = defaultdict(float)
                for turn_start, turn_end, raw in turns:
                    overlap = max(0.0, min(end, turn_end) - max(start, turn_start))
                    if overlap:
                        overlaps[raw] += overlap
                raw_speaker = max(overlaps, key=overlaps.get) if overlaps else None
                enriched.append(
                    TranscriptSegment(
                        start=start,
                        end=end,
                        text=str(item["text"]),
                        speaker_id=speaker_ids.get(raw_speaker) if raw_speaker else None,
                        words=item.get("words") or [],
                    )
                )
            speakers = [
                Speaker(
                    speaker_id=speaker_ids[raw],
                    label=f"Speaker {index + 1}",
                    speaking_seconds=round(duration_by_speaker[raw], 2),
                )
                for index, raw in enumerate(ordered)
            ]
            return DiarizationResult(
                speakers=speakers,
                segments=enriched,
                provider=self.provider_id,
                model=self.model_name,
            )
        except ProcessingError:
            raise
        except Exception as exc:
            raise ProcessingError("DIARIZATION_FAILED", retryable=True) from exc
