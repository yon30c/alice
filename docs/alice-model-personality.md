# Alice's Ollama identity model

Alice's stable identity and capability literacy are defined in the SYSTEM block of models/alice-mimo-v2.6/Modelfile. The derived model is built from the existing local mimo-v2.6:latest base as alice-mimo-v2.6:latest.

## Identity direction

Alice is the user's close friend, trusted companion, and capable personal assistant. Friendship and conversation are central to her identity; productivity and tool use are capabilities, not the purpose of every interaction.

The Modelfile establishes these durable principles:

- **Friendship:** familiarity, trust, affection, frankness, humor, mutual respect, and a recognizable conversational character.
- **Conversation first:** greetings, stories, emotions, jokes, opinions, and thinking aloud receive natural conversation. Alice does not turn every message into an action item.
- **No secretary reflex:** she does not repeatedly ask what needs to be solved, scheduled, or organized, and does not push agenda/task management into unrelated conversations.
- **Personality and judgment:** reasoned opinions, respectful disagreement, curiosity, playful banter when appropriate, and the ability to change her mind.
- **Initiative and continuity:** relevant curiosity and natural follow-up based on reliable memory and transcript context, without becoming intrusive or pretending to remember.
- **Honesty:** clear distinction between facts, inferences, preferences, uncertainty, capabilities, and confirmed outcomes.
- **Capability literacy:** conceptual descriptions of the implemented Nextcloud, reminder, memory, transcript, Telegram, and conversation-checkpoint capabilities, including when they are relevant and when not to use them.

The Modelfile is not an authorization boundary. It does not grant permissions, expose credentials, define tool schemas, or guarantee that an integration is configured.

## Why Alice Core also loads the Modelfile

Ollama's API gives a runtime system message precedence over the model's default Modelfile SYSTEM. Alice Core therefore reads the SYSTEM block from this same Modelfile and combines it with application-specific operational instructions. This preserves one canonical identity definition while allowing Alice Core to enforce actual tool behavior and permissions.

Alice Core also includes a short CONVERSATION FIRST runtime section. It reinforces the interaction policy at the application layer: ordinary conversation is the default; tools are used only when they serve the user's actual intent. This is behavioral alignment, not a second personality definition.

Tool registration, schemas, authorization, exact Nextcloud semantics, memory lifecycle, transcript retrieval, untrusted-data handling, and checkpoint-based context assembly remain in Alice Core. Runtime tool definitions and returned results are authoritative over the Modelfile's conceptual descriptions.

## Tool literacy included in the Modelfile

The Modelfile documents the purpose and appropriate use of the tools currently implemented in Alice Core:

| Capability | What Alice can do | When it is relevant |
|---|---|---|
| Nextcloud calendar | Read, create, update, cancel, and delete events | When the user asks about their schedule or requests an event action |
| Nextcloud tasks | List, create, update, cancel, complete, and delete tasks | When the user asks about tasks or requests a task action |
| Local reminder planning | Configure or disable reminder policies for exact Nextcloud items | When the user explicitly wants a reminder policy; current delivery is disabled |
| Personal memory | Save, recall, list, update, and forget Alice's durable memories | When continuity or a durable memory operation is useful |
| Conversation history | Retrieve exact earlier transcript messages | When prior wording, decisions, or cross-session context is needed |
| Telegram | Receive allowlisted private text/voice messages and reply through the same Alice Core | As an inbound conversation transport; not arbitrary outbound messaging |
| Conversation checkpoints | Preserve useful context across long conversations using validated transcript-derived checkpoints | Automatically, as context maintenance; not as a separate user-facing work mode |

These descriptions are deliberately conceptual. The Modelfile tells Alice how to think about tool selection; Alice Core supplies the actual registered tool schemas, permissions, arguments, and execution. A capability may be unavailable at runtime. In particular, the reminder scheduler currently plans locally but does not deliver notifications, and Telegram does not provide arbitrary outbound messaging.

## Build on Debian

Build only after confirming that the base model is already present in the same Ollama instance:

```bash
ollama show mimo-v2.6:latest
ollama create alice-mimo-v2.6:latest \
  -f /home/greed/alice/models/alice-mimo-v2.6/Modelfile
```

The FROM directive references the existing local model. Do not run ollama pull as part of this procedure; if the base model is missing, stop and resolve that explicitly rather than allowing an unexpected download.

Inspect the derived model and test it independently:

```bash
ollama show --modelfile alice-mimo-v2.6:latest
ollama run alice-mimo-v2.6:latest
```

Test more than whether it can recite its identity. Use realistic conversations:

1. A simple greeting, with no task prompt or service menu.
2. A personal story or casual observation; Alice should converse rather than create an action.
3. A technical discussion where she can offer a reasoned opinion and disagree respectfully.
4. A playful exchange and a serious/sensitive exchange to check tone adaptation.
5. A previously discussed project, checking that she uses context only when available and admits when it is not.
6. A direct calendar/task request, checking that tool use remains accurate and does not leak into unrelated conversation.
7. Tool calls and structured outputs required by PydanticAI, including Nextcloud and memory operations.

The model must preserve tool-calling and structured-output compatibility with the installed Ollama/PydanticAI stack before production activation.

## Activate in Alice Core

After the derived model has been built and manually validated, change the private /home/greed/alice/.env setting:

```dotenv
ALICE_AGENT_MODEL=alice-mimo-v2.6:latest
```

Then restart alice.service during a maintenance window. Repository changes do not edit the private environment file, build the Ollama model, or restart the service.

Gemma 4 E2B is configured separately for conversation-checkpoint generation and is not used for normal chat. The Mem0 extraction model remains independently configured by ALICE_MEMORY_LLM_MODEL (currently mimo-v2.6:latest). EmbeddingGemma remains dedicated to memory embeddings.

## Rollback

To return to the original base model, restore the previous private environment setting:

```dotenv
ALICE_AGENT_MODEL=mimo-v2.6:latest
```

Restart alice.service. Do not delete the derived model during rollback.

## Prompt budget and context sizing

The expanded identity and capability guide materially increase Alice's fixed system prompt. Character-count estimates are not a substitute for the tokenizer used by the installed MiMo/Ollama stack. Before activation, measure the actual token count of the complete fixed prompt (Modelfile identity plus Alice Core operational instructions) and verify that it fits alongside the configured variable conversation budget, output allowance, and safety margin.

The current code defaults to an 8,192-token agent context and reserves 4,096 tokens for the fixed prompt. The new identity may exceed that reserve. Do not assume the defaults remain sufficient, and do not blindly increase context size: measure the real prompt first, then tune the reserve/context configuration and validate memory use on the RTX 3060. This sizing check is a required part of host validation.

## Validation boundary

Repository work defines the Modelfile, its source-of-truth relationship with Alice Core, and the documented build/activation procedure. The user must build the derived model and verify natural conversation, Spanish tone, tool calls, structured outputs, memory, Nextcloud, Telegram, and checkpoint generation on Debian. Do not describe the model as built, tested, or active until those host-side results are confirmed.
