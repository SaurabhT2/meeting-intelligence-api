# Phase 0 golden-meeting evaluation set

The file phase0_golden_meetings.json contains ten synthetic meeting transcripts with expected decisions, actions and open questions.

## Intended use

- Validate structured-notes extraction and schema compatibility.
- Check that action owners and due dates are extracted only when explicitly stated.
- Check that decisions and questions remain grounded in transcript evidence.
- Exercise English, Hindi, Marathi and Hinglish prompt paths provisionally.

## Current limitations

- These are text-only fixtures. They do not measure audio capture, ASR WER/CER, diarization accuracy, noise robustness or timestamp drift.
- The four-language scope is provisional until the owner confirms the Phase 0 benchmark languages.
- Expected notes are a first-pass gold annotation. A human reviewer should approve them before using them as a release-quality gate.
- Do not use generated model outputs as their own ground truth.

## Next acceptance step

Add ten corresponding audio fixtures (with consent-cleared or synthetic speech), review the reference transcripts and annotations, then run each supported ASR/model configuration and record WER/CER, language detection, diarization and notes-quality scores separately.
