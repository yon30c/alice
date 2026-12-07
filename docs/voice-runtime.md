# Alice voice runtime

Status: the Gateway audio routes and lazy GPU-only model lifecycle are implemented and smoke-tested on Debian (7 December 2026). The voice dependency lock, packages, local models, CUDA access under systemd, offline loading, STT and TTS API paths have been validated. Extended latency/concurrency profiling and final voice-quality approval remain pending; Windows desktop validation is separate.

## Runtime placement

All inference remains on the Debian host and must use the RTX 3060 CUDA device:

- Ollama: existing Alice chat, summary, and Mem0 model calls.
- faster-whisper: STT with `device="cuda"` and `compute_type="float16"`.
- Kokoro: TTS with `KPipeline(..., device="cuda")`.

CPU fallback and `device="auto"` are prohibited. If CUDA is missing or a model cannot load on CUDA, the affected voice service must remain unavailable and return a safe 503. Do not silently retry on CPU.

The optional `voice` dependency extra keeps speech packages out of the base Alice installation. It is intended for the Debian service environment, not Alice Desktop.

## Python 3.13 compatibility decision

The latest PyPI releases `kokoro==0.9.4` and `misaki==0.9.4` still declare `Python <3.13`. The upstream repositories contain signed commits that widen their metadata to `<3.14`:

- Kokoro: `dfb907a02bba8152ca444717ca5d78747ccb4bec`
- Misaki: `fba1236595f2d2bf21d414ba6e57d25256afada3`

Alice pins those exact upstream commits through uv rather than bypassing package metadata or installing unpinned `main` branches. The Kokoro change was reported tested with a basic CLI synthesis on Python 3.13; the upstream issue discussion also records a Python 3.13 test on Windows. Alice's Linux + CUDA + Spanish configuration has since passed the Debian endpoint smoke tests recorded below. Full voice-quality evaluation and extended performance profiling remain pending.

## Dependency set

The optional extra in `pyproject.toml` currently selects:

- `faster-whisper==1.2.1`
- Kokoro at the pinned upstream commit above
- Misaki at the pinned upstream commit above
- `torch==2.6.0` from the official PyTorch CUDA 12.4 wheel index
- `python-multipart` for FastAPI multipart uploads

The CUDA 12.4 PyTorch index is selected explicitly for the torch package. faster-whisper/CTranslate2 GPU execution also requires CUDA 12 cuBLAS and cuDNN 9 runtime libraries. The selected PyTorch CUDA wheel supplies its matching CUDA runtime dependencies; verify the actual dynamic-library visibility for CTranslate2 in the systemd service environment before enabling STT.

Install the Debian OS package `espeak-ng` for Kokoro's Spanish G2P fallback. Do not install or run Piper.

## Spanish Kokoro configuration

Kokoro's Spanish language code is `e`. The available female Spanish voice is `ef_dora`; it is a candidate for listening evaluation, not a final voice selection. Keep the server voice configurable until the user approves the sound.

The Spanish pipeline requires the relevant espeak-ng support. It must be initialized with an explicit CUDA device. The pipeline's generated audio chunks are converted to mono PCM16 little-endian at 24 kHz for the HTTP response.

## Model files and network behavior

Model weights must be provisioned deliberately before enabling the audio services. Do not trigger Hugging Face downloads from an API request or silently download models during service startup. The service should use configured local model/cache paths and fail clearly if required assets are absent.

- faster-whisper must use a configured local model directory, not an arbitrary model identifier that causes an implicit download.
- Kokoro model and voice assets must already exist in the configured Hugging Face cache before the service is enabled.
- Record the exact model revision and file hashes in deployment notes after provisioning.

## GPU memory and concurrency

The RTX 3060 has 12 GB VRAM shared by Ollama, faster-whisper, and Kokoro. Do not assume all three model sets can remain resident concurrently. Start with bounded STT and TTS concurrency (one job each), measure model residency and peak VRAM, then decide whether model unload/reload or serialization is needed. Do not solve pressure by moving any inference to CPU.

The extended host profile still to complete should record:

- `nvidia-smi` process and memory snapshots while Ollama is idle and generating.
- faster-whisper model load, transcription latency, and peak VRAM.
- Kokoro model load, first-chunk latency, full synthesis latency, and peak VRAM.
- simultaneous Ollama + STT and Ollama + TTS behavior.
- CUDA/cuBLAS/cuDNN library resolution under the actual systemd service environment.
- Spanish recognition quality and Kokoro voice quality.

## Lockfile and deployment

The user regenerated `uv.lock` with `uv lock`, reviewed the voice dependency resolution, and completed `uv sync --locked --extra voice --python 3.13` in `/srv/alice/voice/venv`. PyTorch 2.6.0+cu124, faster-whisper 1.2.1, Kokoro 0.9.4, Misaki 0.9.4 and PyAV 19.0.2 import successfully. Whisper small and Kokoro assets were deliberately provisioned under `/srv/alice`; Hugging Face offline mode was verified. No system CUDA toolkit was installed.

## Debian host smoke validation — 7 December 2026

The user validated both authenticated endpoints through the running `alice.service` process:

- `POST /v1/audio/speech`: HTTP 200; `ef_dora` generated 282,000 bytes of mono PCM16 at 24 kHz (5.88 seconds).
- `POST /v1/audio/transcriptions`: HTTP 200; faster-whisper recognized the generated sample in Spanish and returned the expected text with a duration of 5.875 seconds.
- PyTorch reported CUDA available on the RTX 3060. CTranslate2 reported one CUDA device and float16 support. The service process could access the NVIDIA device nodes.
- A post-request `nvidia-smi` snapshot showed 1,206 MiB attributed to Alice while two Ollama processes used 6,368 MiB and 1,642 MiB; total use was 9,227 MiB of 12,288 MiB. This is one observed snapshot, not a peak-memory or concurrency benchmark.
- The PyTorch kernel cache warning was resolved by setting `PYTORCH_KERNEL_CACHE_PATH=/srv/alice/torch-cache` and granting that path through systemd `ReadWritePaths`. ONNX Runtime's telemetry-ID persistence warning remains non-critical.

These are endpoint smoke tests, not a full quality, latency, cancellation, simultaneous-load, or Windows client validation. `ef_dora` remains subject to the user's listening approval.

## Gateway implementation status

The repository now contains `alice/audio.py` and mounts its routes from `alice/main.py` behind the same Bearer authentication dependency as chat:

- `POST /v1/audio/transcriptions`: multipart WAV upload, bounded payload/duration, PCM16 validation, mono 16 kHz resampling through PyAV, and faster-whisper CUDA inference from `ALICE_WHISPER_MODEL_PATH`.
- `POST /v1/audio/speech`: Kokoro Spanish synthesis streamed as raw mono PCM16 little-endian at 24 kHz.
- Both engines are loaded lazily. Missing optional packages, missing local assets, or unavailable CUDA produce a safe 503 rather than breaking normal chat startup.
- A shared GPU semaphore serializes STT and TTS inference and rejects overlapping voice work with 429. This is an initial safety guard, not proof that both model sets can remain resident together in 12 GB VRAM.
- Audio model references are cleared during application shutdown. Raw audio is not written by Alice application code; multipart parsing may use Starlette's temporary spooled upload file, which is closed with the form context.

Configuration:
- `ALICE_WHISPER_MODEL_PATH`: required local faster-whisper model directory; no model identifier that can trigger a download.
- `ALICE_STT_MAX_UPLOAD_BYTES` (default 10485760), `ALICE_STT_MAX_SECONDS` (default 60), `ALICE_STT_LANGUAGE` (default `es`).
- `ALICE_KOKORO_REPO_ID` (default `hexgrad/Kokoro-82M`) must already be available in the local Hugging Face cache while offline mode is enabled.
- `ALICE_KOKORO_VOICE` (default candidate `ef_dora`); this is not a user-approved final voice.
- `ALICE_TTS_MAX_CHARACTERS` (default 4000).

Repository implementation and host validation are tracked separately. The Debian endpoint smoke tests above passed. Remaining host work is extended latency/peak-VRAM/concurrency/cancellation profiling and final Spanish voice evaluation; Alice Desktop still requires manual validation on Windows.
