# Alice voice runtime

Status (8 December 2026): Phonon 0.8.1 CUDA synthesis has been validated through the integrated Gateway and Alice Desktop. The authenticated `POST /v1/audio/speech` request returned HTTP 200 with 126,720 bytes of PCM16 audio; the resulting WAV was transferred to Windows and played successfully. Alice Desktop then successfully reproduced an assistant response. The remaining Windows validation items (all approved voices, capture/STT, interruption, recovery, and broader conversation workflows) are still pending.

## Runtime placement

All inference remains on the Debian host and uses the RTX 3060 CUDA device:

- faster-whisper: STT with `device="cuda"` and `compute_type="float16"`.
- Phonon 0.8.1: TTS through the existing compiled CLI executable with `--device cuda`.
- Alice Desktop: microphone capture and PCM playback only; it never runs an inference engine.

CPU fallback is prohibited. If CUDA is missing or an engine cannot initialize on CUDA, the affected voice service returns a safe error. No Piper or Kokoro fallback is provided.

## Phonon executable

The Gateway reuses the already-built executable; it does not compile Rust at application startup, install Python bindings, or load Phonon through a new Python package.

Default executable:
`/srv/alice/tmp/src/phonon-cuda-compat/target/release/ptts`

Default model:
`hf://gradium/phonon-40m-es`

Pinned voice catalog:
`hf://gradium/phonon-voices@da6c9ec0d47be8df5c87c730a3aa97187f3229c3`

The service runs the CLI with explicit `--lang es` and `--device cuda`. It sets `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` for the child process so a request cannot trigger a model or voice download. The model, catalog, and five selected voice assets must already be cached for the service account. `ALICE_PHONON_HF_HOME` optionally overrides `HF_HOME` for the Phonon child only; when unset, Phonon inherits the service's `HF_HOME`. This allows Phonon to use a dedicated cache without changing the cache used by other Alice components.

## Approved voices

| Voice | Spanish variant | Voice ID |
|---|---|---|
| Danae | Mexican | `evfxKSxpDIhmsNoq` |
| Regina | Mexican | `s58clrg2fe0MO7Y-` |
| Rebeca | Mexican | `Sx8m6WdXBG06zwZT` |
| Alba | Spain | `u2UscyAnHilpiwmf` |
| Alicia | Spain | `4701YgRXjkBcg6sL` |

Danae is the initial default. Alice Desktop stores the selected voice ID in its local preferences and sends it with each authenticated TTS request. The Gateway enforces the five-ID allowlist. A voice change applies to the next synthesis request and requires no Alice service restart.

## TTS transport and lifecycle

The Gateway invokes one Phonon CLI subprocess per speech request. Phonon CLI currently writes a WAV file rather than exposing incremental audio chunks. The Gateway therefore:

1. Normalizes the spoken copy with Alice's existing Spanish TTS normalizer.
2. Starts Phonon with the selected voice, pinned catalog, Spanish language, and CUDA device.
3. Writes output into a private temporary directory.
4. Terminates the subprocess if the HTTP client disconnects during synthesis or the configured timeout expires.
5. Validates the WAV as uncompressed mono PCM16 at 24 kHz.
6. Deletes the temporary WAV after reading it and returns raw PCM16LE in bounded HTTP chunks. The Gateway now completes synthesis before creating the HTTP response, so subprocess failures can return an HTTP error rather than a truncated stream after a premature 200. Nonzero Phonon exits retain a bounded stderr diagnostic in the service log; child environment variables and credentials are not logged. The response includes the expected PCM byte length.

Alice Desktop validates the declared PCM byte length against the bytes actually received and rejects truncated or oversized responses. This preserves the existing desktop PCM contract, but audio playback starts after synthesis has completed; it is not true incremental synthesis. The CLI process loads its model for each request. Measure cold-start and warm-cache latency on Debian before considering a persistent service or a different integration. Keep the implementation simple unless measurements justify added infrastructure.

### Integrated playback validation (8 December 2026)

- The authenticated Gateway TTS endpoint returned HTTP 200 and 126,720 bytes for a Regina voice request in PCM16LE, mono, 24 kHz format.
- The PCM payload was packaged as WAV, transferred to the Windows PC, and played successfully with the Windows audio playback API. This independently confirmed that the generated audio was valid and audible.
- Alice Desktop initially displayed its speaking state but produced no audible output. The saved Windows preference selected PortAudio output device `3` (Realtek DirectSound). An isolated `sounddevice.RawOutputStream` tone test succeeded with output device `1` (Realtek MME); setting the local Alice Desktop preference `output_device` to `1` resolved the issue, and the user confirmed that Alice's spoken response was then audible.
- `output_device` is a machine-local PortAudio device index. The value `1` is specific to the validated Windows device enumeration and must not be treated as a portable default or hard-coded for other computers. If speech is silent, inspect the selected output device before changing the Gateway or Phonon runtime.
- This validation confirms one selected voice (Regina) through the integrated path; it does not yet certify all five voices or the complete voice workflow.

The shared GPU semaphore serializes STT and TTS jobs. It is a safety guard, not proof that concurrent Ollama + voice workloads fit in 12 GB VRAM.

## STT runtime

- `ALICE_WHISPER_MODEL_PATH`: required local faster-whisper model directory.
- The Gateway validates uploaded PCM16 WAV, bounds upload size and duration, and resamples to mono 16 kHz through PyAV.
- faster-whisper runs with `device="cuda"`, `compute_type="float16"`, and `local_files_only=True`.
- No model download is permitted at request time.

## Configuration

- `ALICE_PHONON_BIN`: Phonon executable path.
- `ALICE_PHONON_MODEL`: model reference (default `hf://gradium/phonon-40m-es`).
- `ALICE_PHONON_VOICE_CATALOG`: pinned voice catalog reference.
- `ALICE_PHONON_DEFAULT_VOICE`: default approved voice ID (Danae).
- `ALICE_PHONON_TIMEOUT_SECONDS`: synthesis timeout, default 120 seconds.
- `ALICE_TTS_MAX_CHARACTERS`: request text limit, default 4,000.
- `ALICE_TTS_MAX_OUTPUT_BYTES`: temporary WAV/PCM limit, default 64 MiB.
- `ALICE_WHISPER_MODEL_PATH`: required local STT model directory.
- `ALICE_STT_MAX_UPLOAD_BYTES`, `ALICE_STT_MAX_SECONDS`, and `ALICE_STT_LANGUAGE`: existing STT limits and language configuration.

The `voice` dependency extra contains only the active Python runtime dependencies: faster-whisper 1.2.1, python-multipart, and PyTorch 2.6.0+cu124 from the CUDA 12.4 index. Phonon is an external compiled executable and adds no Python package dependency. The committed `uv.lock` was regenerated with `uv lock` and pushed to `main` in commit `bac135d`; `uv tree --locked --package alice-assistant` resolved successfully, with no legacy Kokoro/Misaki packages in the dependency tree.

## Validation ownership

The user runs tests and host-level validation on Debian. Repository changes are not runtime evidence. Remaining validation includes:

- Configure the private service `.env` with the executable/model/catalog paths.
- Confirm the actual systemd service account can execute Phonon and access its cached Hugging Face assets and NVIDIA device nodes.
- Confirm temporary-directory write access under the systemd sandbox.
- Exercise the authenticated Gateway endpoint with all five voice IDs.
- Measure process startup, first audio, total synthesis latency, and peak VRAM.
- Verify cancellation during synthesis and during playback.
- Validate voice persistence and live selection in Alice Desktop on Windows.
- Profile Ollama + STT/TTS resource coexistence on the RTX 3060.

Do not modify or restart the deployed service as part of repository-only work.
