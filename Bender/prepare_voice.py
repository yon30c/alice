"""Explicit one-time setup. The normal assistant never downloads audio models."""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent


def download(url, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file() and destination.stat().st_size:
        print("Disponible:", destination.name, flush=True)
        return
    print("Descargando:", destination.name, flush=True)
    partial = destination.with_name(destination.name + ".part")
    with urlopen(url, timeout=90) as response, partial.open("wb") as output:
        while chunk := response.read(1024 * 1024):
            output.write(chunk)
    partial.replace(destination)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models-only", action="store_true")
    args = parser.parse_args()
    if not args.models_only:
        subprocess.run([sys.executable, "-m", "pip", "install", "--target", str(ROOT / "vendor"),
                        "--only-binary=:all:", "--disable-pip-version-check", "--no-warn-script-location",
                        "-r", str(ROOT / "requirements-voice.txt")], check=True)
    repositories = {
        "Systran/faster-whisper-base": [
            (name, ROOT / "models" / "whisper-base" / name)
            for name in ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
        ],
        "rhasspy/piper-voices": [
            ("es/es_MX/ald/medium/" + name, ROOT / "models" / "piper" / name)
            for name in ("es_MX-ald-medium.onnx", "es_MX-ald-medium.onnx.json", "MODEL_CARD")
        ],
    }
    manifest = {}
    for repository, files in repositories.items():
        with urlopen("https://huggingface.co/api/models/" + repository, timeout=30) as response:
            revision = json.load(response)["sha"]
        for source, destination in files:
            download(f"https://huggingface.co/{repository}/resolve/{revision}/{source}", destination)
            with destination.open("rb") as downloaded:
                digest = hashlib.file_digest(downloaded, "sha256").hexdigest()
            manifest[str(destination.relative_to(ROOT))] = {
                "repository": repository, "revision": revision,
                "sha256": digest,
            }
    (ROOT / "models" / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("Voz local preparada. No se activó el micrófono.", flush=True)


if __name__ == "__main__":
    main()
