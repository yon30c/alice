# Alice Gateway audio contract

Status: the authenticated STT endpoint passed its Debian smoke test on 7 December 2026. Alice Desktop sends the returned non-empty transcript automatically as a persistent chat turn; the local Qt offscreen smoke test verified this handoff. The integrated Phonon endpoint produced audible output in Windows on 8 December; full client and voice-selector validation remains pending.

## Goals and boundaries

- Alice Desktop is a capture/playback client only. It does not run STT, TTS, dialogue, memory, or model inference.
- Debian runs faster-whisper for speech recognition and Phonon as the only initial speech synthesizer.
- Click-to-speak is the only capture mode. A local energy-based detector ends capture after 1.2 seconds of silence following speech; no wake word, background listening, or always-on microphone.
- Recognized text becomes an ordinary persistent Alice chat turn through the existing `POST /v1/chat/completions` contract.
- The canonical transcript stores recognized text and Alice's text answer. Raw microphone audio and generated PCM are transient and are not stored in the conversation database.
- All endpoints require the existing Bearer `ALICE_API_KEY`; they must not expose model paths, host paths, internal errors, or credentials.

The route implementation lives in `alice/audio.py` and is mounted by `alice/main.py` behind Bearer authentication. The deployed STT route passed its Debian smoke test. The integrated Phonon endpoint returned mono PCM16 at 24 kHz and an audible response was confirmed in Windows; full client and voice-selector validation remains pending.

## Transport choice

Use authenticated HTTP requests and streamed HTTP responses. Do not introduce a separate WebSocket server or audio session database in the first iteration.

HTTP keeps the desktop transport simple, works with the existing Gateway authentication and reverse-proxy model, and gives cancellation a clear mechanism: closing the active response/request stream cancels the associated work. A second click cancels local capture; if STT upload has already started, the desktop discards its result when it returns.

## 1. Click-to-speak capture and STT

### Desktop capture

1. User clicks the microphone control to start capture.
2. Desktop captures microphone audio locally and uses an energy-based voice activity detector to find speech and pauses.
3. A second click cancels capture. Otherwise, 1.2 seconds of silence after detected speech ends capture automatically.
4. The client converts the captured signal to mono PCM WAV, 16-bit little-endian, 16 kHz.
5. The client uploads the recording only after the pause is detected; speech recognition remains server-side.

Initial limits proposed for the first implementation:
- Maximum recording duration: 60 seconds.
- Maximum wait for speech after clicking: 10 seconds.
- Silence interval before automatic submission: 1.2 seconds.
- Maximum upload size: 10 MiB.
- Accepted input: WAV containing PCM 16-bit mono or stereo; server normalizes to mono 16 kHz for faster-whisper.
- Reject malformed, unsupported, empty, or over-limit audio with a structured 4xx response.

The limits are initial guardrails and should be configurable on Debian. Do not silently truncate a recording.

### Endpoint

`POST /v1/audio/transcriptions`

Authenticated multipart request:
- `file`: WAV audio bytes.
- `language`: optional BCP-47 language hint; default `es`.
- `response_format`: initially fixed to JSON.

Example response:

```json
{
  "text": "Hola Alice, ¿cómo estás?",
  "language": "es",
  "duration_seconds": 3.42
}
```

The server runs faster-whisper locally. It must not call a cloud transcription API or download a model implicitly at request time. The deployment is GPU-only: initialize faster-whisper with `device="cuda"` and an explicitly selected CUDA compute type (initial candidate: `float16`). Never use `device="auto"`, CPU mode, or a CPU fallback. If CUDA or the selected compute type is unavailable, fail initialization and report a safe service-unavailable error. The exact Whisper model and bounded concurrency limit remain to be selected by profiling on the RTX 3060 12 GB.

An empty transcription must not be submitted to chat. Return a non-empty recognized text to the desktop, which submits it automatically as the next persistent chat turn. The current response schema has no confidence score; if confidence-based gating is added later, define and validate its threshold on the server before enabling automatic submission.

## 2. Persistent chat turn

After receiving a non-empty transcript, the desktop sends it automatically through the existing:

`POST /v1/chat/completions`

The request retains the established persistent contract:
- one new `user` message containing the recognized/edited text;
- `conversation_id`, `conversation_action`, and a fresh per-turn `request_id`;
- retry the same payload with the same `request_id`;
- use `stream: true` for interruptible response generation.

The Gateway persists the recognized text and the final assistant text exactly like typed chat. Do not add audio blobs, transcript copies, or a second audio conversation history.

## 3. Phonon speech synthesis

### Endpoint

`POST /v1/audio/speech`

Authenticated JSON request:
- `input`: assistant text to synthesize.
- `voice`: optional ID from the five approved Phonon voices. If omitted, use Danae.
- `response_format`: fixed to `pcm_s16le` in the first version.

The Gateway invokes the existing Phonon 0.8.1 CLI executable as an isolated CUDA subprocess with `--device cuda`. It generates one temporary WAV per request, validates mono PCM16 at 24 kHz, then returns the samples as bounded HTTP chunks. The CLI does not expose incremental synthesis, so playback begins after the WAV has been generated; this is not true incremental synthesis. The subprocess is terminated if the HTTP client disconnects during generation. CPU fallback and runtime model downloads are prohibited.

Response headers:
- `Content-Type: application/octet-stream` (raw PCM; do not label little-endian samples as RFC 2586 `audio/L16`, which specifies network byte order)
- `X-Audio-Encoding: pcm_s16le`
- `X-Audio-Sample-Rate: 24000`
- `X-Audio-Channels: 1`

The initial output format is mono signed 16-bit little-endian PCM at 24 kHz. No full WAV file needs to be buffered before playback. Desktop consumes chunks on a playback worker and must not block Qt's UI thread. The implementation uses `sounddevice` on Windows and validates the PCM response headers before playback.

The five user-approved voices are selectable in Alice Desktop settings: Danae (Mexican Spanish, `evfxKSxpDIhmsNoq`), Regina (Mexican Spanish, `s58clrg2fe0MO7Y-`), Rebeca (Mexican Spanish, `Sx8m6WdXBG06zwZT`), Alba (Spain Spanish, `u2UscyAnHilpiwmf`), and Alicia (Spain Spanish, `4701YgRXjkBcg6sL`). The Gateway accepts only these IDs; Danae is the default. Phonon is always invoked with `--device cuda`; missing executable, cached model/voice assets, or CUDA support returns a safe service error. No Piper or Kokoro fallback is provided.

## 4. Streaming and interruption

### Assistant generation

The desktop uses the existing chat endpoint with `stream: true`. It reads SSE deltas and incrementally renders text. The Interrumpir button and Escape close the active response. When the user interrupts:
- close the active HTTP response;
- stop accepting further deltas;
- the Gateway's streaming generator observes disconnect/cancellation and marks the persistent request retryable according to the existing turn state machine;
- if the user retries, reuse the exact same `request_id` and message payload.

Do not generate a new request ID just because the user pressed Stop or the network disconnected.

### Speech playback

TTS is a separate request after text has been received. The desktop closes the TTS response and stops its audio output stream when playback is interrupted. This cancels further synthesis/output for that HTTP request. A speech cancellation must not delete or alter the already completed text turn.

If the user interrupts while text is still being generated, cancel the chat stream first and do not start TTS for an incomplete answer. If the user interrupts only playback, keep the completed text answer in the transcript.

No standalone cancellation endpoint is required initially. If later measurements show that HTTP disconnect propagation is unreliable through the deployed network stack, add a narrowly scoped cancellation resource tied to an authenticated request ID; do not build a general remote process-control API.

## 5. Desktop state machine

Alice Desktop now implements the core states below in its repository code. Manual Windows/Gateway validation remains pending:
- `idle`: continuous microphone is paused, or the chat view is selected.
- `listening`: the microphone is continuously open in the voice view; local voice activity detection waits for speech and a 1.2-second pause.
- `transcribing`: a completed WAV segment is sent to the Gateway for faster-whisper processing. Segments are processed sequentially.
- `thinking`: chat SSE stream active. Additional recognized phrases wait until the current persistent turn completes.
- `speaking`: Phonon PCM playback active. Detecting a user utterance stops TTS and routes that phrase through remote STT as the next turn.
- `interrupted`: active chat or speech stream was deliberately closed.
- `error`: operation failed; show a safe message and preserve retry semantics where applicable.

Listening starts automatically when the voice view is selected, pauses when the chat view is shown, and can be paused/resumed with the microphone control. There is no speech-start timeout while waiting between phrases. Acoustic echo cancellation is not implemented; headphones are recommended when enabling barge-in during playback.

The UI may capture and play audio locally, but all STT/TTS/model work stays on Debian. The UI must remain responsive: capture, upload, SSE consumption, PCM playback, and cancellation run outside the Qt main thread.

## 6. Security, privacy, and resource controls

- Require Bearer authentication for all audio endpoints.
- Enforce request body size, decoded duration, allowed WAV encoding, and bounded concurrent STT/TTS jobs.
- Do not write raw audio to persistent disk by default. If temporary buffering is unavoidable, use a private temporary location and delete it after the request.
- Do not log audio bytes, recognized text, full prompts, or API keys. Log request IDs, durations, status, and safe error categories only.
- Apply explicit request timeouts and cancellation cleanup.
- Limit synthesis input length and queue depth; reject overload with 429/503 and a retry hint.
- Do not expose filesystem paths, model internals, tracebacks, or raw exception text to the desktop.
- Keep API key in the Windows process environment/secure secret configuration, never in preferences or source code.

## 7. Implementation order

1. Reuse the already-built Phonon 0.8.1 CUDA CLI; do not add Python bindings or a second synthesizer. Keep model and voice assets cached before enabling the endpoint.
2. Keep faster-whisper CUDA-only and invoke Phonon with `--device cuda`; no automatic device selection or CPU fallback.
3. [x] Implement and smoke-test `POST /v1/audio/transcriptions` on Debian with bounded uploads and CUDA inference.
4. [x] Implement and smoke-test `POST /v1/audio/speech` using the agreed PCM format.
5. [x] Add streaming chat support to Alice Desktop and implement disconnect cancellation with retryable idempotent turns; manual runtime validation remains pending.
6. [x] Adapt the preserved Bender microphone capture code into a client-only PCM/WAV recorder; no local Piper/Whisper engines are included.
7. [x] Add a playback worker and stop control; integrate continuous voice-view capture with pause detection -> server STT -> automatic persistent chat turns -> Phonon playback.
8. [ ] Complete peak-VRAM, latency, simultaneous Ollama + STT/TTS, and cancellation profiling on Debian.

Do not install, download, or configure anything on the server as part of repository-only work. The user performs host-level setup and validation.


## 8. Phonon runtime configuration

The Gateway reuses the existing executable; it does not compile Rust, install Python bindings, or load a second TTS engine in Python.

- `ALICE_PHONON_BIN`: executable path (default: `/srv/alice/tmp/src/phonon-cuda-compat/target/release/ptts`).
- `ALICE_PHONON_MODEL`: cached model reference (default: `hf://gradium/phonon-40m-es`).
- `ALICE_PHONON_VOICE_CATALOG`: pinned catalog reference; the host must already have the catalog and selected voice assets cached.
- `ALICE_PHONON_DEFAULT_VOICE`: default approved voice ID (Danae).
- `ALICE_PHONON_TIMEOUT_SECONDS`: synthesis deadline (default 120 seconds).
- `ALICE_TTS_MAX_OUTPUT_BYTES`: temporary WAV/PCM size limit (default 64 MiB).

The child process receives Hugging Face offline flags so requests cannot trigger downloads. Temporary WAV files are created in a private temporary directory and removed after conversion. The shared GPU semaphore continues to serialize STT and TTS. Alice's Spanish normalizer is applied once per request; the desktop splits very long answers into ordered requests to stay below the 4,000-character limit.
