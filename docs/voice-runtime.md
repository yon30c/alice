# Alice voice runtime

Status: dependency strategy documented; the audio runtime and endpoints are not yet implemented or deployed.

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

Alice pins those exact upstream commits through uv rather than bypassing package metadata or installing unpinned `main` branches. The Kokoro change was reported tested with a basic CLI synthesis on Python 3.13; the upstream issue discussion also records a Python 3.13 test on Windows. Neither source establishes that Alice's full Linux + CUDA + Spanish configuration has been validated. That remains an explicit host test.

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

The first host validation must record:

- `nvidia-smi` process and memory snapshots while Ollama is idle and generating.
- faster-whisper model load, transcription latency, and peak VRAM.
- Kokoro model load, first-chunk latency, full synthesis latency, and peak VRAM.
- simultaneous Ollama + STT and Ollama + TTS behavior.
- CUDA/cuBLAS/cuDNN library resolution under the actual systemd service environment.
- Spanish recognition quality and Kokoro voice quality.

## Lockfile and deployment

After reviewing this dependency change, regenerate `uv.lock` with the project's pinned uv toolchain and review the resulting PyTorch/CUDA and Git source entries before deployment. Do not run `uv sync` on the Debian host until the lockfile has been reviewed. No server package or model installation is part of this repository change.
