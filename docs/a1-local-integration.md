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
- The existing Ollama model metadata reported an embedding length of 512. The check below keeps that value explicit; the actual vector length must be confirmed against `/api/embed` before Cognee ingestion.

No model downloads or Ollama service changes are part of A1.

## Dependency pins

The project pins the direct dependencies:

- `pydantic-ai-slim[openai]==2.77.0` — PydanticAI's OpenAI-compatible/Ollama provider.
- `cognee==1.6.11` — local memory engine.

Both releases declare support compatible with Python 3.13. Transitive dependencies are resolved into `uv.lock` on the Debian host and should then be committed. Do not invent a lockfile by hand.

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

Before starting Cognee, ask the already-running Ollama service for one embedding. This does not download a model or change Ollama configuration:

```bash
curl -sS http://127.0.0.1:11434/api/embed \
  -H 'Content-Type: application/json' \
  -d '{"model":"embeddinggemma-2:740m-q8_0","input":"Alice local embedding dimension check"}' \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print("dimensions:", len(d["embeddings"][0]))'
```

The configured value is 512 because that is what the host's earlier Ollama model metadata reported. The response from the actual embedding endpoint is authoritative. If it reports another dimension, stop here and report the output; do not ingest into a vector store with a mismatched dimension.

## Run the PydanticAI tool-cycle check

Load only the non-secret local configuration variables from `.env` into the current shell:

```bash
set -a
. ./.env
set +a
uv run python scripts/a1_pydantic_ai_tool_check.py
```

The script asks the model to call a Python function with 19 and 23. It records the function invocation in Python and fails if the function was not actually executed or received different arguments. This distinguishes a real tool cycle from a model merely returning tool-call-shaped JSON.

## Run the Cognee memory check

With the same shell environment:

```bash
uv run python scripts/a1_cognee_memory_check.py
```

This check uses:

- `LLM_PROVIDER=ollama`, with the bare host URL `http://127.0.0.1:11434` (no `/v1` suffix for Cognee's default native structured-output backend).
- `EMBEDDING_PROVIDER=ollama`, with the native endpoint `http://127.0.0.1:11434/api/embed`.
- `EMBEDDING_DIMENSIONS=512`, subject to the preceding live dimension check.
- Embedded Ladybug graph storage and LanceDB vector storage, under `ALICE_COGNEE_DATA`.
- `TELEMETRY_DISABLED=1`.

Cognee's current support matrix does not list the selected Gemma4 tag as a validated graph-extraction model. It may log an advisory warning, and the actual structured extraction/recall must be confirmed on the host. This is not a request to switch or compare models. Do not silently substitute another model.

The smoke dataset is intentionally persistent and is not automatically pruned. Its default location is `.local/cognee`, ignored by Git. It does not use or modify the proposed production data directory.

## What to send back

Share the output of these commands:

```bash
uv --version
uv lock
uv sync --locked
uv run python scripts/a1_pydantic_ai_tool_check.py
uv run python scripts/a1_cognee_memory_check.py
```

Also include the embedding-dimension output. Redact private paths or other sensitive information if needed.

## A1 completion criteria

- [ ] uv 0.13.10 available for the user account.
- [ ] `uv.lock` generated and committed.
- [ ] Dependencies install successfully on Python 3.13.5.
- [ ] PydanticAI executes the Python tool through the selected Ollama model.
- [ ] Ollama embedding endpoint returns the expected vector dimension.
- [ ] Cognee stores and recalls the sample using local LLM and embeddings.
- [ ] Cognee data is stored under the explicitly configured local directory.
- [ ] No model downloads, external inference providers, or existing service changes were needed.

Do not mark these criteria complete until the user provides the Debian output.
