# Multilingual ASR benchmark

This benchmark runs the repository's local Faster-Whisper transcription engine against a consent-cleared reference-audio manifest. It reports language identification accuracy, mean language confidence and word error rate (WER), globally and per expected language.

## Manifest format

CSV columns:

- `sample_id` (optional): stable unique identifier; generated from the row number when omitted.
- `audio_path`: path to an audio file, absolute or relative to the manifest.
- `expected_language`: ISO language code; use `|` to allow multiple acceptable codes (for example `hi|en` for a genuine code-switched sample).
- `reference_text`: human-reviewed verbatim reference transcript, including the script actually spoken.

Start from `tests/fixtures/multilingual_asr/manifest.template.csv`. The template intentionally contains no audio and is not an acceptance dataset. For a starter evaluation, include separate English, Hindi and Marathi samples plus genuine code-switched Hinglish samples with `en|hi` as the accepted language set. Do not add customer or participant recordings without documented consent and permission to retain them in the repository.

## Run

From the API repository root:

```powershell
python scripts/evaluate_multilingual_asr.py --manifest tests/fixtures/multilingual_asr/manifest.csv --model-size medium --device cpu --compute-type int8 --output artifacts/multilingual-cpu.json
python scripts/evaluate_multilingual_asr.py --manifest tests/fixtures/multilingual_asr/manifest.csv --model-size medium --device cuda --compute-type float16 --output artifacts/multilingual-gpu.json
```

The model must already be available to Faster-Whisper. CPU/GPU runs must use the same manifest and model size. Compare WER and language accuracy alongside latency and memory/VRAM measurements; do not compare results from different sample sets.

## Interpretation

- Language accuracy is the proportion of samples where the detected language is in the manifest's accepted language set.
- Mean language confidence is the arithmetic mean of Faster-Whisper's language probability.
- WER is edit distance over normalized Unicode word tokens divided by reference-token count. The tokenizer preserves Devanagari combining marks.
- Per-language metrics include a code-switched sample in each accepted language group; report sample counts with every metric.
- A zero-sample manifest, missing file, missing reference text or missing expected language is a hard failure.

## Acceptance boundary

The harness and manifest contract are repository implementation. Full feature verification additionally requires a reviewed, consent-cleared reference-audio corpus covering English (`en`), Hindi (`hi`), Marathi (`mr`) and Hinglish/code-switching (accepted labels such as `en|hi`); human review of transcript and language labels; and comparable CPU/GPU runs. Synthetic placeholder files are used only by unit tests and are not benchmark evidence.
