# Phase 0 scheduler and VRAM validation

## Scheduler policy

The local agent checks work in this order:

1. Live transcription chunks — latency-sensitive provisional transcript.
2. Interactive meeting Q&A.
3. Meeting notes generation.
4. Batch full-recording transcription.

The worker loop processes one item at a time. The scheduler also owns a single-permit semaphore so future multi-threaded dispatch cannot overlap model work accidentally. It does not preempt an inference task already in progress; priority is applied when selecting the next task.

The live chunk queue itself is ordered by session and chunk index. It uses Postgres leases, requeues expired claims, bounds retries, and supplies the previous successful chunk as prompt context. Live timestamps are shifted back to the source recording timeline before persistence.

## VRAM measurement procedure

Run this on the Windows/WSL2 machine that owns the GPU, not on GitHub-hosted CI:

1. Start the local worker with WHISPER_MODEL_SIZE=large-v3 and confirm that the Whisper model is loaded by processing a representative recording.
2. Load the configured Ollama model and run one notes or Q&A request so it remains resident.
3. In a second terminal, run:

   python scripts/measure_gpu_vram.py --duration-seconds 180 --interval-seconds 1 --require-ollama-model qwen2.5:7b --output artifacts/gpu-vram-large-v3-qwen2.5.csv

4. Retain the CSV with the machine GPU model, driver version, Whisper model, Ollama model, and workload description.
5. Repeat with the intended long-transcription plus interactive-notes workload. Record peak total VRAM, free VRAM, per-process memory and GPU utilization.

The script samples NVIDIA telemetry only. It does not upload measurements, call Vercel, or invoke a paid service.

## Acceptance still required

- Run the measurement on the actual target GPU; no hardware measurement is claimed by this repository change.
- If both models do not fit with safe headroom, implement model unloading or a resource-aware admission policy before enabling concurrent inference.
- Run a long transcription while submitting interactive Q&A and verify that the interactive queue starts promptly after the current non-preemptible task finishes.
- Record measured queue wait, inference duration, peak VRAM, and any out-of-memory/retry behavior.
