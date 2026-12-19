# Hermes capability port plan

Alice is an agent manager, not a fork of the Hermes application. This document tracks the reusable Hermes capabilities that should be ported into Alice's existing Work runtime.

Reference: https://github.com/NousResearch/hermes-agent
Reference version: upstream `main`, inspected 2026-12-18.
Hermes is MIT licensed. Any substantial source copied from Hermes must retain the upstream copyright and license notice. This plan is an architectural mapping, not a claim that the listed features are implemented.

## Porting rules

- Reuse Alice's existing Work persistence, checkpoints, leases, conversation store, tool permissions, and InferenceGate.
- Keep the normal conversational path direct. Delegation is selected only for work that benefits from it.
- Keep the local inference limit: concurrent scheduling does not mean concurrent local model generations.
- Never trust child self-reports as proof of side effects or artifact creation.
- Give each child a fresh, minimal context and only the capabilities required for its task.
- Do not import Hermes as a runtime dependency or copy its provider-specific infrastructure wholesale.

## Capability map

| Hermes capability | Upstream reference | Alice status | Port decision |
| --- | --- | --- | --- |
| Isolated child agents and focused context | `agent/subagents/spawn.py`, `child_run.py` | Partial | Keep PydanticAI child instances; add role/capability filtering and child-specific identity. |
| Dependency-aware batch delegation | `agent/subagents/batch.py`, `tools/delegate_tool_tasks.py` | Partial | Keep Alice task graph; add explicit task groups and independent completion semantics. |
| Child lifecycle registry | `agent/subagents/registry.py` | Missing | Add durable child registry backed by Work checkpoints; expose list/get/control operations. |
| Progress events and live transcripts | `agent/subagents/progress.py`, `live_log.py` | Partial | Persist structured progress events and surface concise status to the parent/user. |
| Pause, resume, steer, interrupt | `agent/subagents/registry.py`, `sessions.py` | Missing | Port bounded control actions; never allow a child to override parent policy or permissions. |
| Restart recovery and resumable children | `agent/subagents/resumable.py`, `auto_resume.py` | Partial | Reconcile child state with existing Work lease/checkpoint recovery. |
| Output contracts and schema validation | `agent/subagents/output_schema.py`, `results.py` | Partial | Keep typed outputs; add artifact handles and deterministic verification. |
| Child toolset inheritance/filtering | `agent/subagents/toolsets.py` | Partial | Replace blanket inheritance with least-privilege capability profiles. |
| Nested delegation / orchestrator role | `agent/subagents/config.py`, `spawn.py` | Missing | Add bounded depth and role-based delegation; leaf workers cannot spawn children. |
| Failure classification and recovery hints | `agent/subagents/recovery_hints.py`, `results.py` | Partial | Preserve one supervisor recovery round initially; classify transient, blocked, invalid-output and permanent failures. |
| Background execution and result delivery | `agent/subagents/background.py`, `batch.py` | Partial | Reuse Alice's detached Work runtime and durable request lifecycle. |
| Worker ledger / attribution | `agent/subagents/worker_ledger.py` | Missing | Use existing Work IDs and events; do not add a second database. |
| Workspace isolation | `agent/subagents/worktree.py` | Missing | Add isolated per-work workspaces only when a safe filesystem/terminal capability is implemented. |
| Specialist skills | `tools/skills_tool.py`, `tools/skill_manager_tool.py` | Partial | Introduce capability discovery/skill manifests; do not install arbitrary skills automatically. |
| Terminal execution and process lifecycle | `tools/terminal_tool.py`, `process_registry.py` | Missing | Add a separate sandboxed workspace backend with explicit policy and approval gates. |
| Browser automation | `tools/browser_tool.py`, `browser_session.py` | Missing | Treat as an optional specialist capability/backend, not part of the manager core. |
| MCP tool discovery | `tools/mcp_tool_discovery.py`, `tools/mcp_tool_agent.py` | Missing | Add discovery only after capability permissions and provenance are defined. |

## Recommended implementation order

1. **Agent registry and capability profiles** — describe available local/external agents, supported task types, tool capabilities, execution mode, and limits. This enables Alice to select specialists instead of hard-coding roles.
2. **Lifecycle controls and progress** — list active children, inspect status, pause/resume/interrupt, and record progress through the existing Work event/checkpoint store.
3. **Least-privilege toolsets** — children receive only the tools required by their task; parent-only and side-effect tools remain unavailable unless explicitly granted.
4. **Artifact verification** — workers return stable artifact handles; the manager checks existence/content and runs objective-specific verification before completion.
5. **Workspace/terminal backend** — isolated workspaces, bounded commands, process tracking, timeouts, resource limits, and approval gates for destructive or external side effects.
6. **Nested orchestration and independent completion** — bounded depth, leaf/orchestrator roles, task groups, and early delivery only when a dependent parent action can proceed.
7. **Optional specialist backends** — Hermes or other external agents can be registered behind the same adapter without making Alice depend on their internal framework.

## Explicitly out of scope for the manager core

Hermes-specific provider adapters, billing/account systems, OAuth credentials, Telegram/Discord gateways, its full terminal/browser application, and its separate persistence/session stack. These belong in optional specialist backends only when there is a concrete use case.
