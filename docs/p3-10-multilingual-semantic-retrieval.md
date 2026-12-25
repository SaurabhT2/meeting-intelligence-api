# P3-10 — Multilingual semantic retrieval

## Scope

Add opt-in multilingual embeddings to the existing local Ollama retrieval path. English remains on the current `nomic-embed-text` model until an operator installs and validates the multilingual model.

## Model selection

Use `nomic-embed-text-v2-moe` as the initial multilingual candidate:

- Ollama model package: approximately 958 MB.
- Model card reports approximately 305M active parameters (475M total).
- Supports approximately 100 languages.
- Default embedding dimension is 768, matching the existing `extensions.vector(768)` storage contract; no schema migration is required.
- Maximum input length is 512 tokens.
- The model expects `search_document: ` for transcript chunks and `search_query: ` for query vectors.

The model name is part of the persisted index key. Existing `nomic-embed-text` vectors remain separate; no vector from one model is compared with a query vector from another.

## Feature gate and activation

The code adds two API settings:

- `MEETING_MULTILINGUAL_EMBEDDINGS_ENABLED`: defaults to `false`.
- `MEETING_MULTILINGUAL_EMBEDDING_MODEL`: defaults to `nomic-embed-text-v2-moe`.

Do not enable the feature until the model is installed on the Local Agent that executes Ollama requests:

```powershell
ollama pull nomic-embed-text-v2-moe
ollama list
```

After confirming the model is available, set the API feature flag and model setting, restart the API/worker, and enqueue indexing for the target meetings. The flag remains off in this change so a deployment cannot start sending requests to an unavailable model.

## Evaluation gate

Before production activation, build a language-stratified dataset from approved, non-sensitive meeting excerpts and human-authored relevant-evidence labels. Include at least English, Hindi, Marathi and Hinglish. Compare the existing model and the multilingual candidate using:

- Recall@5 and Recall@10
- MRR and nDCG@10
- Citation precision and evidence-grounding rate
- Latency and memory use on the actual Local Agent hardware

Record per-language results, not only a single aggregate score. Keep lexical retrieval as the fallback when embeddings are unavailable. Do not mark P3-10 fully accepted until the Local Agent model availability and language-stratified evaluation pass.

## Safety and compatibility

- Existing 768-dimensional vector schema and owner-scoped retrieval boundaries are unchanged.
- Model-specific prefixes are applied consistently to document and query inputs.
- Existing model configuration and behavior remain unchanged when the feature flag is false.
- No external embedding API or cloud inference provider is introduced.
- Existing embeddings are not deleted or rewritten by this feature.
