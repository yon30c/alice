# A1 — Local integration proof

## Scope

A1 prepares a reproducible Python environment and provides two manual integration checks:

1. PydanticAI must call the existing Ollama Chat Completions endpoint and execute a Python function.
2. Cognee must ingest and recall a small dataset using the configured local Ollama LLM and embedding model.

These scripts are manual host checks, not automated tests. They have **not** been executed by repository maintenance. The user runs them on Debian and shares the output before A1 is marked complete.

> **Current-host note (2026-12-02):** the original A1 Cognee smoke procedure below describes embedded Ladybug + LanceDB storage. The server has since been configured for PostgreSQL/PGVector and Neo4j, and Cognee's relational migrations have been applied. The old embedded-store smoke script is therefore not an accurate validation of the current host configuration. Do not run it unchanged. The current storage integration still needs a purpose-built, non-destructive verification of PostgreSQL/PGVector and Neo4j persistence. See [architecture](architecture.md), [roadmap](roadmap.md) and the [Cognee authorization review](cognee-authorization-review.md).

## Host facts already observed

- Debian 13 (trixie), Python 3.13.5.
- Ollama 0.40.16, listening on `127.0.0.1:11434`.
- Agent model: `gemma4:e2b-it-q4_K_M`.
- Embedding model: `embeddinggemma-2:740m-q8_0`.
- The live Ollama `/api/embed` endpoint returns 768 dimensions.
- Cognee 1.6.11 relational migrations reached `3cb1c5e71f26` on PostgreSQL; PGVector extension 0.8.0 is installed.
- Cognee relational tables include `users`, `datasets`, `dataset_database` and `acls`; no datasets or `ds_*` schemas have been created yet.
- The local Neo4j image is available; graph ingestion and persistence have not yet been validated end to end.

No model downloads or Ollama service changes are part of A1. Cognee may fetch the small tokenizer metadata file identified by `HUGGINGFACE_TOKENIZER`; this is not a model-weight download and does not provide inference.

## Dependency pins

The project declares these direct dependencies:

- `pydantic-ai-slim[openai]==2.77.0` — PydanticAI's OpenAI-compatible/Ollama provider.
- `cognee==1.6.11` — local memory engine.
- `pydantic>=2.10,<3` — direct typed configuration/report models.
- `psycopg[binary]>=3.2,<4`, `sqlalchemy>=2.0.36,<3` — direct read-only PostgreSQL preflight connection and catalog queries.

The server's i7-3770 predates Haswell and does not support AVX2. The default LanceDB wheel is compiled for Haswell (AVX2 + FMA + F16C), and the observed `_lancedb.abi3.so` invalid-opcode crash confirms that wheel cannot run on this CPU. An initial attempt to replace Cognee's pinned LanceDB 0.39.x with `lancedb-compat==0.41.0` was rejected by uv because its Lance namespace requirements conflict with Cognee 1.6.11's Pylance pin. Do not force incompatible Lance/Pylance versions.

This blocker applies to the original embedded LanceDB vector path. The current host configuration uses PostgreSQL/PGVector, so do not spend further effort on a custom LanceDB wheel unless the project deliberately returns to that backend.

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
uv lock --check
uv sync --locked
```

The `.env` file is ignored by Git. Do not publish it. `uv lock --check` verifies that the committed lockfile matches `pyproject.toml` without rewriting it. If it fails, stop and review the dependency change; do not silently regenerate the lock on the server. Resolve and review lockfile changes separately, then commit them before using `uv sync --locked`.

This installs the declared Cognee 1.6.11 dependency into Alice's project-local `.venv`; it does not install packages globally, use `sudo`, create a Cognee dataset, or connect to PostgreSQL/Neo4j.

## Verify the installed Cognee package without opening a database

After `uv sync --locked`, run:

```bash
uv run python scripts/verify_cognee_installation.py
```

This read-only package check verifies the installed Cognee/Ladybug/LanceDB distribution versions against the reviewed pins and confirms that the expected upstream worker files are present in the Cognee distribution. It reads Python package metadata and the wheel's installed file list; it does not import Cognee, start a worker, open a database, create a dataset, contact Ollama, or modify server services.

A successful result confirms package installation only. It does not validate Neo4j/PGVector connectivity, Cognee adapter compatibility, worker execution, memory ingestion, or recall.

### Backend-specific test boundary

The current host's intended Cognee backend is Neo4j + PostgreSQL/PGVector. Keep the first Cognee integration checks on that configured backend and use an explicitly authorized disposable dataset through MemoryGateway. Do not run the retired embedded-store smoke check.

The Alice-owned Ladybug/LanceDB workers are a separate embedded-backend experiment. The host's Intel i7-3770 lacks AVX2, and the standard LanceDB wheel is already known to fail on this CPU with an invalid-opcode crash. Installing the Python package does not make that runtime compatible. Do not import or execute LanceDB in a test process on this host until a compatible build/runtime has been separately established. The package metadata verifier deliberately avoids importing it.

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

## Cognee memory check — legacy embedded-store procedure

**Do not run this section unchanged on the current host.** It documents the original embedded Ladybug/LanceDB smoke test and is retained as historical setup detail until the script is replaced with a PostgreSQL/PGVector + Neo4j check.

The Cognee script loads the repository's `.env` automatically; no `source .env` step is needed. The legacy embedded-store configuration expected:

- `LLM_PROVIDER=ollama`, `LLM_MODEL=gemma4:e2b-it-q4_K_M`, and `LLM_ENDPOINT=http://127.0.0.1:11434`.
- `EMBEDDING_PROVIDER=ollama`, `EMBEDDING_MODEL=embeddinggemma-2:740m-q8_0`, and `EMBEDDING_ENDPOINT=http://127.0.0.1:11434/api/embed`.
- `EMBEDDING_DIMENSIONS=768`.
- `HUGGINGFACE_TOKENIZER=google/embeddinggemma-2`.
- `TELEMETRY_DISABLED=1`.

Cognee treats an Ollama model tag as a Hugging Face repository identifier when it tries to infer a tokenizer. The explicit `HUGGINGFACE_TOKENIZER` points it to the matching EmbeddingGemma 2 tokenizer instead. Cognee downloads tokenizer metadata from Hugging Face on first use; it does not download model weights or change the Ollama service. The tokenizer is used for chunk-size token counting.

The legacy command `uv run python -u scripts/a1_cognee_memory_check.py` is now deliberately disabled. The script selected embedded Ladybug/LanceDB and called `cognee.remember()` / `cognee.recall()` without an explicit Cognee identity, so it could trigger Cognee's implicit default-user fallback. Do not bypass the guard or run the old code. A replacement must go through the MemoryGateway contract in [memory-gateway-contract.md](memory-gateway-contract.md), use an explicit service identity and tenant/dataset scope, and be approved before it provisions a disposable dataset. The old embedded-store procedure is retained here only as historical context.

Cognee's current support matrix does not list the selected Gemma4 tag as a validated graph-extraction model. It may log an advisory warning, and the actual structured extraction/recall must be confirmed on the host. This is not a request to switch or compare models. Do not silently substitute another model.

The legacy smoke dataset was intentionally persistent and not automatically pruned. Its default location was `.local/cognee`, ignored by Git. Do not assume it represents or verifies the current PostgreSQL/Neo4j data stores.

## What to send back

For the remaining A1 host validation, share:
- the PydanticAI tool-cycle output and exit code;
- confirmation that the current PostgreSQL/PGVector and Neo4j services are reachable from the Alice environment;
- the results of a new purpose-built memory round trip using the current Cognee storage configuration, including the final dataset identity and recall result;
- confirmation that no cloud inference provider was contacted.

Redact credentials, database URLs, tokens and other secrets.

## A1 completion criteria

- [ ] uv 0.13.10 available for the user account.
- [ ] `uv.lock` generated and committed.
- [ ] Dependencies install successfully on Python 3.13.5.
- [ ] PydanticAI executes the Python tool through the selected Ollama model.
- [x] Ollama embedding endpoint returns 768 dimensions.
- [ ] Cognee stores and recalls a sample using the current PostgreSQL/PGVector + Neo4j configuration.
- [ ] Cognee data persists across a controlled restart.
- [ ] No model-weight downloads, external inference providers, or existing service changes were needed.

Do not mark these criteria complete until the user provides the Debian output.
