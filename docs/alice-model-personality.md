# Alice's Ollama identity model

Alice's stable conversational identity is stored in the Ollama Modelfile at `models/alice-mimo-v2.6/Modelfile`. The base weights remain the existing local `mimo-v2.6:latest`; the derived model is named `alice-mimo-v2.6:latest`.

## Why this is the source of truth

The Modelfile contains the stable role, feminine conversational identity, personality, tone, professional judgment, opinions, curiosity, initiative, and honesty/continuity principles. It does not grant tools, permissions, credentials, host access, or infrastructure authority.

Ollama's API uses a runtime system message in preference to the model's default Modelfile `SYSTEM` message. Alice Core therefore reads the `SYSTEM` block from this same Modelfile and combines it with its application-specific operational instructions. This preserves one canonical identity definition while allowing Alice Core to enforce tool-specific behavior. Do not copy the personality into a second prompt constant.

Tool permissions, Nextcloud semantics, memory operations, transcript retrieval, untrusted-data handling, request context, and Work Manager contracts remain in Alice Core. A Modelfile is not an authorization boundary.

## Build on Debian

Build only after confirming that the base model is already present in the same Ollama instance:

```bash
ollama show mimo-v2.6:latest
ollama create alice-mimo-v2.6:latest \
  -f /home/greed/alice/models/alice-mimo-v2.6/Modelfile
```

The `FROM` directive references the existing local model. Do not run `ollama pull` as part of this procedure; if the base model is missing, stop and resolve that explicitly rather than allowing an unexpected download.

Inspect the derived model and test its identity independently:

```bash
ollama show --modelfile alice-mimo-v2.6:latest
ollama run alice-mimo-v2.6:latest
```

Try ordinary Spanish conversation, a request where Alice should offer a reasoned opinion, a situation where she should disagree respectfully, and a follow-up that tests whether she admits when context is unavailable. Also verify that the derived model still supports the tool-calling behavior required by PydanticAI before switching production traffic.

## Activate in Alice Core

After the derived model has been built and manually validated, change the private `/home/greed/alice/.env` setting:

```dotenv
ALICE_AGENT_MODEL=alice-mimo-v2.6:latest
```

Then restart `alice.service` during a maintenance window. This repository change does not edit the private environment file, build the Ollama model, or restart the service.

The summary model remains independently configured by `ALICE_SUMMARY_MODEL` and defaults to the base `mimo-v2.6:latest`, so summaries do not inherit the conversational persona unless explicitly configured. The Mem0 extraction model remains independently configured by `ALICE_MEMORY_LLM_MODEL` (currently `mimo-v2.6:latest`). The embedding model is also unchanged. The model alias affects only Alice's main conversational agent unless the operator explicitly changes other settings.

## Rollback

To return to the original base model, restore the previous private environment setting:

```dotenv
ALICE_AGENT_MODEL=mimo-v2.6:latest
```

Restart `alice.service`. Do not delete the derived model during rollback; retaining it makes reactivation straightforward and does not alter the base model.

## Validation boundary

Repository work only defines the Modelfile, its source-of-truth relationship with Alice Core, and the documented build/activation procedure. The user must build the derived model and verify Spanish behavior, Ollama tool calls, PydanticAI structured outputs, memory, Nextcloud tools, and normal/Work Manager requests on Debian. Do not describe the model as built, tested, or active until those host-side results are confirmed.
