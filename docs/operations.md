# Operations notes

## Current deployment status

Alice is not deployed. This repository contains documentation, configuration baselines and A1 manual integration scripts. No service, port, container, database or host directory should be inferred to exist. The A1 scripts have not been executed on the user's Debian host.

## Host safety requirements

Before any deployment change on the Debian host:

1. Inspect existing Docker containers, networks, volumes and compose projects read-only.
2. Confirm how Open WebUI reaches Ollama today.
3. Determine the correct network path from Alice Core to Ollama and Open WebUI.
4. Choose a dedicated persistent data directory under `/srv/docker/alice/` only after checking ownership, free space and mount layout.
5. Keep secrets outside Git and restrict permissions on environment files.
6. Avoid publishing internal service ports to the LAN unless explicitly required.
7. Back up relevant configuration before any change.
8. Make changes incrementally and provide a rollback path.

## Proposed data layout

This is a proposal, not an instruction to create it yet:

```text
/srv/docker/alice/
├── compose.yaml
├── .env
├── config/
├── data/
│   ├── conversations/
│   ├── cognee/
│   ├── approvals/
│   └── audit/
└── backups/
```

Source code remains in the Git repository and must not be mixed with mutable runtime data.

## A1 local development

A1 uses a user-level uv installation and a project-local `.venv`. Runtime memory created by the A1 Cognee check defaults to `.local/cognee` in the checkout; that directory is ignored by Git. It is a disposable development location, not the final production data path.

Cognee's LLM and embedding providers must both be explicitly configured to the existing local Ollama instance. Its graph/vector stores are embedded (Ladybug and LanceDB); do not add a Postgres or vector database container for A1. The actual Ollama embedding vector length must be checked before writing data.

Follow [A1 local integration](a1-local-integration.md) for the commands and expected evidence.

## Test and validation policy

The user performs test execution and host-level validation on Debian. Do not claim tests passed based only on code review or GitHub commits. Record supplied command output and observed results in project status documentation when available.
