# A1 — Local integration proof

> **Historical procedure; memory acceptance is complete.** This document preserves the original A1 setup notes. Its Neo4j/PGVector assumptions, old embedded smoke instructions and pending Lance/Pylance compatibility gates are superseded. The final stack is Cognee 1.6.11 + PostgreSQL 17 metadata + LadybugDB 0.22.3 graph + LanceDB 0.39.0 vectors. The user completed the disposable Gateway checks, the 24-test targeted suite and guarded production persistence validation across two fresh Python processes. See [roadmap](roadmap.md), [memory phase closure](memory-phase-closure.md) and [production memory smoke](cognee-production-memory-smoke.md). Do not use this file's legacy Cognee commands as a current memory acceptance test.

## Scope

A1 prepares a reproducible Python environment and provides two manual integration checks:

1. PydanticAI must call the existing Ollama Chat Completions endpoint and execute a Python function.
2. Cognee must ingest and recall a small dataset using the configured local Ollama LLM and embedding model.

The scripts described here were manual host checks, not automated tests. Their original memory procedure was superseded by the final single-user MemoryGateway validation; this file is retained as historical setup/provenance, not as an open memory-phase gate.

**Final host note:** the selected and validated configuration is PostgreSQL 17 for Cognee relational metadata, LadybugDB 0.22.3 for graph storage and LanceDB 0.39.0 for vector storage. Neo4j and PGVector are not selected backends. The pinned LanceDB/Pylance components were built for the i7-3770 and the native Cognee/Gateway flow passed the recorded disposable and production checks.

## Host facts already observed

- Debian 13 (trixie), Python 3.13.5.
- Ollama 0.40.16, listening on `127.0.0.1:11434`.
- Agent model: `gemma4:e2b-it-q4_K_M`.
- Embedding model: `embeddinggemma-2:740m-q8_0`.
- The live Ollama `/api/embed` endpoint returns 768 dimensions.
- Cognee 1.6.11 uses PostgreSQL 17 for relational metadata; LadybugDB 0.22.3 and LanceDB 0.39.0 are the selected graph/vector backends.
- The production Alice Cognee identity was provisioned and verified; the guarded production memory smoke passed and removed its exact temporary dataset.

No model downloads or Ollama service changes are part of A1. Cognee may fetch the small tokenizer metadata file identified by `HUGGINGFACE_TOKENIZER`; this is not a model-weight download and does not provide inference.

## Dependency pins

The project declares these direct dependencies:

- `pydantic-ai-slim[openai]==2.77.0` — PydanticAI's OpenAI-compatible/Ollama provider.
- `cognee==1.6.11` — local memory engine.
- `pydantic>=2.10,<3` — direct typed configuration/report models.
- `psycopg[binary]>=3.2,<4`, `sqlalchemy>=2.0.36,<3` — direct read-only PostgreSQL preflight connection and catalog queries.

The server's i7-3770 predates Haswell and does not support AVX2. The default LanceDB wheel is compiled for Haswell (AVX2 + FMA + F16C), and the observed `_lancedb.abi3.so` invalid-opcode crash confirms that wheel cannot run on this CPU. An initial attempt to replace Cognee's pinned LanceDB 0.39.x with `lancedb-compat==0.41.0` was rejected by uv because its Lance namespace requirements conflict with Cognee 1.6.11's Pylance pin. Do not force incompatible Lance/Pylance versions.

The CPU blocker was resolved by building and validating the pinned LanceDB 0.39.0 and Pylance 12.0.0 components with a compatible baseline. The final native Cognee path uses those builds; do not substitute PGVector.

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

This installs the declared Cognee 1.6.11 dependency into Alice's project-local `.venv`; it does not install packages globally, use `sudo`, create a Cognee dataset, or connect to the database.

## Verify the installed Cognee package without opening a database

After `uv sync --locked`, run:

```bash
uv run python scripts/verify_cognee_installation.py
```

This read-only package check verifies the installed Cognee/Ladybug/LanceDB distribution versions against the reviewed pins and confirms that the expected upstream worker files are present in the Cognee distribution. It reads Python package metadata and the wheel's installed file list; it does not import Cognee, start a worker, open a database, create a dataset, contact Ollama, or modify server services.

A successful result confirms package installation only. It does not validate database connectivity, runtime adapter behavior, memory ingestion, or recall.

### Backend-specific test boundary

The selected LadybugDB/LanceDB native backend is now validated. The former custom worker/proxy experiment was removed; the active Gateway delegates storage and lifecycle to Cognee's native adapters. The standard prebuilt LanceDB wheel was not suitable for the i7-3770, but the user-built CPU-compatible LanceDB/Pylance wheels passed the required checks.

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

**Retired historical procedure — do not run.** It documents the original embedded Ladybug/LanceDB smoke test, which lacked an explicit identity and is not the final validated procedure. The final native MemoryGateway smoke runners are documented separately.

The Cognee script loads the repository's `.env` automatically; no `source .env` step is needed. The legacy embedded-store configuration expected:

- `LLM_PROVIDER=ollama`, `LLM_MODEL=gemma4:e2b-it-q4_K_M`, and `LLM_ENDPOINT=http://127.0.0.1:11434`.
- `EMBEDDING_PROVIDER=ollama`, `EMBEDDING_MODEL=embeddinggemma-2:740m-q8_0`, and `EMBEDDING_ENDPOINT=http://127.0.0.1:11434/api/embed`.
- `EMBEDDING_DIMENSIONS=768`.
- `HUGGINGFACE_TOKENIZER=google/embeddinggemma-2`.
- `TELEMETRY_DISABLED=1`.

Cognee treats an Ollama model tag as a Hugging Face repository identifier when it tries to infer a tokenizer. The explicit `HUGGINGFACE_TOKENIZER` points it to the matching EmbeddingGemma 2 tokenizer instead. Cognee downloads tokenizer metadata from Hugging Face on first use; it does not download model weights or change the Ollama service. The tokenizer is used for chunk-size token counting.

The legacy command `uv run python -u scripts/a1_cognee_memory_check.py` is now deliberately disabled. The script selected embedded Ladybug/LanceDB and called `cognee.remember()` / `cognee.recall()` without an explicit Cognee identity, so it could trigger Cognee's implicit default-user fallback. Do not bypass the guard or run the old code. A replacement must go through the MemoryGateway contract in [memory-gateway-contract.md](memory-gateway-contract.md), use an explicit service identity and tenant/dataset scope, and be approved before it provisions a disposable dataset. The old embedded-store procedure is retained here only as historical context.

Cognee's current support matrix does not list the selected Gemma4 tag as a validated graph-extraction model. It may log an advisory warning, and the actual structured extraction/recall must be confirmed on the host. This is not a request to switch or compare models. Do not silently substitute another model.

The legacy smoke dataset procedure is retired. The completed disposable and production smoke runners are separately documented and clean up only their exact uniquely named datasets.

## Historical handoff notes

The original A1 handoff checklist below was superseded by the completed memory phase and final deployment. In particular, no PostgreSQL/PGVector or Neo4j connectivity check is applicable to the selected architecture. Do not repeat the old memory round trip; its final disposable and guarded production results are recorded in [memory phase closure](memory-phase-closure.md) and [production memory smoke](cognee-production-memory-smoke.md).

Any remaining PydanticAI tool-cycle check is an independent A1 concern and does not reopen or block the completed Cognee memory phase.

## A1 completion status

The old Cognee-specific A1 checklist and legacy scripts are superseded by the completed A3 MemoryGateway acceptance. The final memory stack, disposable integration suite, 24-test targeted unit suite, production identity check and two-process production persistence smoke all passed. A1 setup notes above remain historical; do not treat the old PGVector/Neo4j or legacy embedded smoke commands as current instructions.
