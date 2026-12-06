#!/usr/bin/env bash
set -Eeuo pipefail

# Build the exact Lance/Pylance 12.0.0 source for pre-Haswell x86_64 CPUs.
# This script does not install packages or modify the active Python environment.

readonly REPO_URL="https://github.com/lance-format/lance.git"
readonly SOURCE_TAG="v12.0.0"
readonly PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly ARTIFACT_ROOT="${PROJECT_ROOT}/.artifacts/pylance-12.0.0-cpu-compat"
readonly SOURCE_DIR="${ARTIFACT_ROOT}/source"
readonly WHEEL_DIR="${ARTIFACT_ROOT}/wheels"

fail() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

command -v git >/dev/null || fail "git is required."
command -v rustc >/dev/null || fail "Rust is required (rustc >= 1.91.0)."
command -v cargo >/dev/null || fail "cargo is required."
command -v maturin >/dev/null || fail "maturin >= 1.10 is required."
command -v protoc >/dev/null || fail "Protocol Buffers compiler (protoc) is required."
command -v python3 >/dev/null || fail "python3 is required."
command -v cc >/dev/null || fail "A C compiler is required."
command -v c++ >/dev/null || fail "A C++ compiler is required."
command -v pkg-config >/dev/null || fail "pkg-config is required."

[[ "$(uname -s)" == "Linux" ]] || fail "This script currently targets Linux only."
[[ "$(uname -m)" == "x86_64" ]] || fail "This script targets x86_64 only."

# Linux exposes the SSE3 CPUID feature as "pni" in /proc/cpuinfo.
cpu_flags="$(awk -F: '/^flags[[:space:]]*:/ { print $2; exit }' /proc/cpuinfo)"
for flag in cx16 lahf_lm popcnt pni ssse3 sse4_1 sse4_2; do
    [[ " ${cpu_flags} " == *" ${flag} "* ]] || fail "CPU lacks x86-64-v2 feature: ${flag}"
done

rust_version="$(rustc --version | awk '{print $2}')"
python3 - "$rust_version" <<'PY'
import sys

version = tuple(int(part) for part in sys.argv[1].split(".")[:3])
if version < (1, 91, 0):
    raise SystemExit(f"Rust 1.91.0 or newer is required; found {sys.argv[1]}")
PY

maturin_version="$(maturin --version | awk '{print $2}')"
python3 - "$maturin_version" <<'PY'
import sys

version = tuple(int(part) for part in sys.argv[1].split(".")[:2])
if version < (1, 10):
    raise SystemExit(f"maturin 1.10 or newer is required; found {sys.argv[1]}")
PY

# Cargo environment overrides can supersede RUSTFLAGS. Refuse an ambiguous build.
[[ -z "${CARGO_ENCODED_RUSTFLAGS:-}" ]] || fail "Unset CARGO_ENCODED_RUSTFLAGS before building."
[[ -z "${CARGO_BUILD_RUSTFLAGS:-}" ]] || fail "Unset CARGO_BUILD_RUSTFLAGS before building."
[[ -z "${CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_RUSTFLAGS:-}" ]] || fail "Unset the target-specific Cargo RUSTFLAGS override."

mkdir -p "$ARTIFACT_ROOT" "$WHEEL_DIR"

if [[ ! -d "$SOURCE_DIR/.git" ]]; then
    git clone --filter=blob:none --no-checkout "$REPO_URL" "$SOURCE_DIR"
fi

origin="$(git -C "$SOURCE_DIR" remote get-url origin)"
[[ "$origin" == "$REPO_URL" ]] || fail "Unexpected source origin: $origin"

git -C "$SOURCE_DIR" fetch --depth 1 origin "refs/tags/$SOURCE_TAG:refs/tags/$SOURCE_TAG"
tag_commit="$(git -C "$SOURCE_DIR" rev-parse "${SOURCE_TAG}^{commit}")"
git -C "$SOURCE_DIR" checkout --detach "$tag_commit"

actual_commit="$(git -C "$SOURCE_DIR" rev-parse HEAD)"
[[ "$actual_commit" == "$tag_commit" ]] || fail "Unexpected source commit: $actual_commit"

[[ -f "$SOURCE_DIR/Cargo.lock" ]] || fail "Pinned source checkout is missing Cargo.lock."
[[ -f "$SOURCE_DIR/.cargo/config.toml" ]] || fail "Pinned source checkout is missing .cargo/config.toml."
[[ -f "$SOURCE_DIR/python/.cargo/config.toml" ]] || fail "Pinned Python checkout is missing python/.cargo/config.toml."
[[ -f "$SOURCE_DIR/python/pyproject.toml" ]] || fail "Pinned source checkout is missing python/pyproject.toml."

python3 - "$SOURCE_DIR" <<'PY'
import sys
import tomllib
from pathlib import Path

root = Path(sys.argv[1])
cargo = tomllib.loads((root / "Cargo.toml").read_text())
pyproject = tomllib.loads((root / "python/pyproject.toml").read_text())

if cargo["workspace"]["package"]["version"] != "12.0.0":
    raise SystemExit("Lance workspace source is not version 12.0.0.")
if cargo["workspace"]["package"]["rust-version"] != "1.91.0":
    raise SystemExit("Unexpected Lance 12.0.0 Rust minimum version.")
if pyproject["project"]["name"] != "pylance":
    raise SystemExit("Python project is not pylance.")
PY

printf 'Building Pylance %s from %s\n' "$SOURCE_TAG" "$actual_commit"
printf 'CPU baseline: x86-64-v2 (pre-Haswell compatible)\n'
printf 'Rust: %s | maturin: %s | protoc: %s\n' "$rust_version" "$maturin_version" "$(protoc --version)"

# Both the workspace and python/.cargo configs default x86_64 Linux to Haswell.
# RUSTFLAGS overrides those target-specific rustflags for this build.
(
    cd "$SOURCE_DIR/python"
    RUSTFLAGS="-C target-cpu=x86-64-v2" maturin build --release --interpreter python3 --out "$WHEEL_DIR"
)

shopt -s nullglob
wheels=("$WHEEL_DIR"/pylance-12.0.0-*.whl)
[[ "${#wheels[@]}" -eq 1 ]] || fail "Expected exactly one pylance 12.0.0 wheel; found ${#wheels[@]}."

printf '\nBuild artifact:\n%s\n' "${wheels[0]}"
sha256sum "${wheels[0]}"
printf '\nThe wheel has NOT been installed. Validate it in a disposable environment before using Cognee.\n'
