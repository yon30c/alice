# Alice Gateway audio contract

Status: the contract and repository-side Gateway endpoints are implemented. Both authenticated audio endpoints passed smoke tests through the deployed Debian `alice.service` on 7 December 2026. The Windows desktop client has not yet been manually validated against that Gateway; extended latency, concurrency, cancellation and voice-quality profiling remain pending.

## Goals and boundaries

- Alice Desktop is a capture/playback client only. It does not run STT, TTS, dialogue, memory, or model inference.
- Debian runs faster-whisper for speech recognition and Kokoro as the only initial speech synthesizer.
- Push-to-talk is the only capture mode. No wake word, background listening, or always-on microphone.
- Recognized text becomes an ordinary persistent Alice chat turn through the existing `POST /v1/chat/completions` contract.
- The canonical transcript stores recognized text and Alice's text answer. Raw microphone audio and generated PCM are transient and are not stored in the conversation database.
- All endpoints require the existing Bearer `ALICE_API_KEY`; they must not expose model paths, host paths, internal errors, or credentials.

The route implementation lives in `alice/audio.py` and is mounted by `alice/main.py` behind Bearer authentication. On 7 December 2026, the user confirmed HTTP 200 from STT and TTS through the running systemd service. TTS returned mono PCM16 at 24 kHz; STT correctly transcribed the generated Spanish sample. This smoke test does not replace the pending full profile or Windows client validation.

## Transport choice

Use authenticated HTTP requests and streamed HTTP responses. Do not introduce a separate WebSocket server or audio session database in the first iteration.

HTTP keeps the desktop transport simple, works with the existing Gateway authentication and reverse-proxy model, and gives cancellation a clear mechanism: closing the active response/request stream cancels the associated work. The desktop must close the active connection when the user presses Stop or releases an explicit cancel control.

## 1. Push-to-talk capture and STT

### Desktop capture

1. User presses and holds the microphone control.
2. Desktop captures microphone audio locally; release ends capture.
3. The client converts the captured signal to mono PCM WAV, 16-bit little-endian, 16 kHz.
4. The client sends the recording only after push-to-talk ends. No audio is uploaded while the user is still holding the button.

Initial limits proposed for the first implementation:
- Maximum recording duration: 60 seconds.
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

An empty or low-confidence transcription must not be submitted to chat automatically. Return the recognized text to the desktop for confirmation/editing, then let the user send it.

## 2. Persistent chat turn

After the user accepts the transcript, the desktop sends it through the existing:

`POST /v1/chat/completions`

The request retains the established persistent contract:
- one new `user` message containing the recognized/edited text;
- `conversation_id`, `conversation_action`, and a fresh per-turn `request_id`;
- retry the same payload with the same `request_id`;
- use `stream: true` for interruptible response generation.

The Gateway persists the recognized text and the final assistant text exactly like typed chat. Do not add audio blobs, transcript copies, or a second audio conversation history.

## 3. Kokoro speech synthesis

### Endpoint

`POST /v1/audio/speech`

Authenticated JSON request:
- `input`: assistant text to synthesize.
- `voice`: optional configured Kokoro voice identifier. If omitted, use the single server-configured default.
- `response_format`: fixed to `pcm_s16le` in the first version.

The Gateway runs Kokoro locally with an explicit `device="cuda"` and streams raw PCM chunks as they become available. CPU fallback is prohibited; CUDA initialization failure must fail the TTS service clearly.

Response headers:
- `Content-Type: application/octet-stream` (raw PCM; do not label little-endian samples as RFC 2586 `audio/L16`, which specifies network byte order)
- `X-Audio-Encoding: pcm_s16le`
- `X-Audio-Sample-Rate: 24000`
- `X-Audio-Channels: 1`

The initial output format is mono signed 16-bit little-endian PCM at 24 kHz. No full WAV file needs to be buffered before playback. Desktop consumes chunks on a playback worker and must not block Tkinter's UI thread. The implementation uses `sounddevice` on Windows and validates the PCM response headers before playback.

The exact female, natural, calm Kokoro voice is selected/configured on Debian after listening tests. Do not hardcode an unverified voice ID in the desktop or offer Piper/another TTS engine as fallback. Verify `torch.cuda.is_available()` before loading Kokoro and treat a CUDA model-load failure as a service error, never as permission to retry on CPU.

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
- `idle`: waiting.
- `capturing`: push-to-talk button held and microphone active.
- `transcribing`: upload sent; faster-whisper processing.
- `confirming`: recognized text displayed for user confirmation/editing.
- `thinking`: chat SSE stream active.
- `speaking`: Kokoro PCM playback active.
- `interrupted`: active chat or speech stream was deliberately closed.
- `error`: operation failed; show a safe message and preserve retry semantics where applicable.

The UI may capture and play audio locally, but all STT/TTS/model work stays on Debian. The UI must remain responsive: capture, upload, SSE consumption, PCM playback, and cancellation run outside the Tk main thread.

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

1. Resolve and document Python/package compatibility for the existing Python 3.13 application environment. The optional `voice` extra pins upstream Kokoro and Misaki commits with Python 3.13 metadata support; see `docs/voice-runtime.md`. Add server-side configuration and lifecycle without implicit model downloads.
2. Require CUDA for Ollama, faster-whisper, and Kokoro. Make CUDA initialization a hard requirement for both audio engines; no automatic device selection or CPU fallback.
3. [x] Implement and smoke-test `POST /v1/audio/transcriptions` on Debian with bounded uploads and CUDA inference.
4. [x] Implement and smoke-test `POST /v1/audio/speech` using the agreed PCM format.
5. [x] Add streaming chat support to Alice Desktop and implement disconnect cancellation with retryable idempotent turns; manual runtime validation remains pending.
6. [x] Adapt the preserved Bender microphone capture code into a client-only PCM/WAV recorder; no local Piper/Whisper engines are included.
7. [x] Add a playback worker and stop control; integrate push-to-talk -> STT -> transcript confirmation -> persistent chat -> Kokoro playback.
8. [ ] Complete peak-VRAM, latency, simultaneous Ollama + STT/TTS, and cancellation profiling on Debian.

Do not install, download, or configure anything on the server as part of repository-only work. The user performs host-level setup and validation.
