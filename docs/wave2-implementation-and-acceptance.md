# Wave 2 implementation and acceptance gates

## P1-07 — multilingual transcription and language detection

The Faster-Whisper worker already supports automatic language identification when the transcription job has no explicit language. The worker passes `language=None` to the engine and persists the detected language and confidence.

Install the CPU evaluation dependencies with `pip install .[dev,asr]` (or use the existing `gpu` extra for CUDA), then run a repeatable local benchmark with consent-cleared audio and human-reviewed reference transcripts:

```csv
audio_path,expected_language,reference_text
samples/english.wav,en,"The approved English reference transcript."
samples/hindi.wav,hi,"स्वीकृत हिंदी संदर्भ प्रतिलेख।"
samples/marathi.wav,mr,"मान्यताप्राप्त मराठी संदर्भ मजकूर."
samples/hinglish.wav,hi|en,"We will review the plan कल सुबह."
```

```powershell
python -m scripts.evaluate_multilingual_asr --manifest .\samples\multilingual.csv --model-size medium --device cuda --compute-type int8_float16 --output .\artifacts\multilingual-asr-results.json
```

The script reports language identification accuracy, mean language confidence and word error rate overall and per sample. No sample audio or reference transcript is committed; benchmark acceptance remains open until the owner supplies consent-cleared representative audio and reviewed references.

## P1-08 — speaker diarisation

The optional pyannote adapter and cross-client speaker label correction/display paths are present. Diarization remains disabled by default and requires an owner-provided Hugging Face token with access to the configured gated model. Do not enable it by default or place a token in source control. Install the optional model dependencies with `pip install .[diarization]`, configure `HF_TOKEN` in the local environment, then run `scripts/evaluate_diarization.py` with an `audio_path,reference_rttm,uri` manifest to calculate DER against human-annotated RTTM references. Acceptance still requires reviewed multi-speaker audio covering overlap, language variation and noisy conditions, plus speaker-attribution error review.

## P2-13 — alternative ASR adapter

An opt-in local whisper.cpp provider is available through the provider registry. It requires a separately installed `whisper-cli` executable and a local GGML model file. It does not call a hosted inference provider and is not selected by default.

Worker environment:

```env
WHISPER_PROVIDER=whisper.cpp
WHISPER_CPP_BINARY=whisper-cli
WHISPER_CPP_MODEL_PATH=/absolute/path/to/ggml-base.bin
WHISPER_CPP_THREADS=4
WHISPER_CPP_TIMEOUT_SECONDS=1800
```

Run provider conformance tests with `pytest tests/test_whisper_cpp_provider.py`. Real-audio comparison against Faster-Whisper remains a local workstation acceptance step; no binary or model weights are added to this repository.

## P2-27 — completion and failure notifications

Terminal transcription success and final failure now enqueue owner-scoped, deduplicated inbox notifications. Retryable failures do not generate terminal notifications. The Android, iOS and Web inbox surfaces can read and dismiss them.

An optional Firebase HTTP v1 sender is implemented. It only runs when the owner has enabled push in notification preferences, configured an FCM project and service-account JSON as worker secrets, installed the optional `push` extra, and registered an Android device token. Example worker setup: `pip install .[push]`, `FCM_PROJECT_ID=...`, and `FCM_SERVICE_ACCOUNT_JSON=...`. No credentials are committed. Live delivery still requires owner-provided credentials and a non-production device for acceptance; no production deployment is included.
