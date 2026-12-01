# A1 — Local integration proof

## Scope

A1 prepares a reproducible Python environment and provides two manual integration checks:

1. PydanticAI must call the existing Ollama Chat Completions endpoint and execute a Python function.
2. Cognee must ingest and recall a small dataset using the configured local Ollama LLM and embedding model.

These scripts are manual host checks, not automated tests. They have **not** been executed by repository maintenance. The user runs them on Debian and shares the output before A1 is marked complete.

## Host facts already observed

- Debian 13 (trixie), Python 3.13.5.
- Ollama 0.40.16, listening on `127.0.0.1:11434`.
- Agent model: `gemma4:e2b-it-q4_K_M`.
- Embedding model: `embeddinggemma-2:740m-q8_0`.
- The live Ollama `/api/embed` endpoint returns 768 dimensions.

No model downloads or Ollama service changes are part of A1. Cognee may fetch the small tokenizer metadata file identified by `HUGGINGFACE_TOKENIZER`; this is not a model-weight download and does not provide inference.

## Dependency pins

The project pins the direct dependencies:

- `pydantic-ai-slim[openai]==2.77.0` — PydanticAI's OpenAI-compatible/Ollama provider.
- `cognee==1.6.11` — local memory engine.
The server's i7-3770 predates Haswell and does not support AVX2. The default LanceDB wheel is compiled for Haswell (AVX2 + FMA + F16C), and the observed `_lancedb.abi3.so` invalid-opcode crash confirms that wheel cannot run on this CPU.

An initial attempt to replace Cognee's pinned LanceDB 0.39.x with `lancedb-compat==0.41.0` was rejected by uv: the compat release requires `lance-namespace>=0.13.0`, while Cognee 1.6.11 pins `pylance>=12.0.0,<12.1.0`, which requires `lance-namespace<0.12`. The attempted override was reverted. Do not force incompatible Lance/Pylance versions: Cognee explicitly requires matching Lance core versions for its compaction path.

The next implementation decision is to build a CPU-baseline-compatible wheel for the exact LanceDB 0.39 line from its source, or evaluate a different persistent local vector adapter compatible with Cognee 1.6.11. No alternative has been selected or validated yet.

Transitive dependencies are resolved into `uv.lock` on the Debian host and should then be committed. Do not invent a lockfile by hand.

## Install uv safely

Install uv for the current user only; do not use `sudo` and do not install it into the Alice repository.

First inspect the official installer:

```bash
curl -LsSf https://astral.sh/uv/0.13.10/install.sh | less
```

Then install the pinned uv release:

```bash
curl -LsSf https://astral.sh/uv/0.13.10/install.sh | sh
```

Open a new shell, or load the user profile, then confirm:

```bash
uv --version
```

Expected version: `uv 0.13.10`. If the command is not found, check that `$HOME/.local/bin` is in `PATH`; do not use root to work around a PATH issue.

## Prepare the project environment

From the cloned Alice repository:

```bash
cd /path/to/alice
cp .env.example .env
uv lock
uv sync --locked
```

The `.env` file is ignored by Git. Do not publish it. The lock operation creates `uv.lock` from the exact direct pins and the current Python/platform resolution. Commit that generated lockfile after reviewing it.

## Confirm the embedding output dimension

EmbeddingGemma 2's published model card documents a native 768-dimensional output and Matryoshka truncation options that include 512. The actual running Ollama endpoint is authoritative.

Before starting Cognee, request one embedding from the already-running Ollama service:

```bash
curl -sS http://127.0.0.1:11434/api/embed \
  -H 'Content-Type: application/json' \
  -d '{"model":"embeddinggemma-2:740m-q8_0","input":"Alice local embedding dimension check"}' \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print("dimensions:", len(d["embeddings"][0]))'
```

The Cognee script repeats this check and stops before ingestion if the live vector length differs from `EMBEDDING_DIMENSIONS`. Do not mix vector dimensions in an existing store.

## Run the PydanticAI tool-cycle check

Load the local configuration from `.env` into the current shell:

```bash
set -a
. ./.env
set +a
uv run python scripts/a1_pydantic_ai_tool_check.py
```

The script asks the model to call a Python function with 19 and 23. It records the function invocation in Python and fails if the function was not actually executed or received different arguments. This distinguishes a real tool cycle from a model merely returning tool-call-shaped JSON.

## Run the Cognee memory check

The Cognee script loads the repository's `.env` automatically; no `source .env` step is needed. Ensure the file contains:

- `LLM_PROVIDER=ollama`, `LLM_MODEL=gemma4:e2b-it-q4_K_M`, and `LLM_ENDPOINT=http://127.0.0.1:11434`.
- `EMBEDDING_PROVIDER=ollama`, `EMBEDDING_MODEL=embeddinggemma-2:740m-q8_0`, and `EMBEDDING_ENDPOINT=http://127.0.0.1:11434/api/embed`.
- `EMBEDDING_DIMENSIONS=768`.
- `HUGGINGFACE_TOKENIZER=google/embeddinggemma-2`.
- `TELEMETRY_DISABLED=1`.

Cognee treats an Ollama model tag as a Hugging Face repository identifier when it tries to infer a tokenizer. The explicit `HUGGINGFACE_TOKENIZER` points it to the matching EmbeddingGemma 2 tokenizer instead. Cognee downloads tokenizer metadata from Hugging Face on first use; it does not download model weights or change the Ollama service. The tokenizer is used for chunk-size token counting.

Run the check in unbuffered mode so progress messages remain visible even if a library terminates execution unexpectedly:

```bash
uv run python -u scripts/a1_cognee_memory_check.py
```

The script emits `[A1]` checkpoints around imports, configuration, `cognee.remember()`, and `cognee.recall()`. Share the complete output, including the last checkpoint and the shell exit code, if execution stops before the final dataset and recall lines. The last checkpoint identifies the operation that had started but had not reported completion; do not infer that memory was stored or recalled merely because the process returned exit code zero.

This check currently targets embedded Ladybug graph storage and LanceDB vector storage under `ALICE_COGNEE_DATA`. It cannot complete on the current i7-3770 because the published LanceDB wheel executes an unsupported CPU instruction. The vector backend compatibility issue remains open; do not run the Cognee check again until a compatible backend has been selected.

Cognee's current support matrix does not list the selected Gemma4 tag as a validated graph-extraction model. It may log an advisory warning, and the actual structured extraction/recall must be confirmed on the host. This is not a request to switch or compare models. Do not silently substitute another model.

The smoke dataset is intentionally persistent and is not automatically pruned. Its default location is `.local/cognee`, ignored by Git. It does not use or modify the proposed production data directory.

## What to send back

Share the complete output of the Cognee integration check, including its final `[A1]` checkpoint and shell exit code, plus the output of the PydanticAI check and embedding-dimension output. Redact private paths or other sensitive information if needed.

## A1 completion criteria

- [ ] uv 0.13.10 available for the user account.
- [ ] `uv.lock` generated and committed.
- [ ] Dependencies install successfully on Python 3.13.5.
- [ ] PydanticAI executes the Python tool through the selected Ollama model.
- [ ] Ollama embedding endpoint returns the configured vector dimension.
- [ ] Cognee stores and recalls the sample using local LLM and embeddings.
- [ ] Cognee data is stored under the explicitly configured local directory.
- [ ] No model-weight downloads, external inference providers, or existing service changes were needed.

Do not mark these criteria complete until the user provides the Debian output.
