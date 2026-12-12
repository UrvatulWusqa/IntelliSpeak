"""Downloads CrisperWhisper weights and converts them for CTranslate2, at image
build time, so a cold start never downloads anything (spec 7.2).

    python analysis/dev/fetch_models.py --backend ct2 medium [turbo large]
    python analysis/dev/fetch_models.py --vad /models/vad/silero_vad.onnx
    python analysis/dev/fetch_models.py --vad analysis/dev/models/silero_vad.onnx   (laptop: tests, replay)

Standalone on purpose (no imports from the analysis package): the Dockerfile
runs it before the package code is copied, so code changes don't rebuild the
model layers. Weights go to HF_HOME, converted models to CRISPERWHISPER_CACHE.
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

# Silero VAD (MIT), taken from the pinned PyPI wheel and checked by hash.
VAD_PACKAGE = "silero-vad==6.3"
VAD_MEMBER = "silero_vad/data/silero_vad.onnx"
VAD_SHA256 = "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31"


def fetch(size: str, backend: str, quantization: str) -> str:
    from crisperwhisper.model import resolve_model_id

    model_id = resolve_model_id(size)
    if backend == "ct2":
        from crisperwhisper.converter import ensure_ct2_model

        return str(ensure_ct2_model(model_id, quantization=quantization))
    from huggingface_hub import snapshot_download

    return snapshot_download(model_id)


def fetch_vad(dest: Path) -> Path:
    if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == VAD_SHA256:
        return dest
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([sys.executable, "-m", "pip", "download", VAD_PACKAGE, "--no-deps", "--only-binary=:all:", "--disable-pip-version-check",
                        "-d", tmp, "-q"], check=True)
        wheel = next(Path(tmp).glob("*.whl"))
        with zipfile.ZipFile(wheel) as zf:
            data = zf.read(VAD_MEMBER)
    digest = hashlib.sha256(data).hexdigest()
    if digest != VAD_SHA256:
        raise SystemExit(f"silero_vad.onnx hash mismatch: {digest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return dest


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch CrisperWhisper models for the image.")
    parser.add_argument("sizes", nargs="*", choices=["small", "medium", "turbo", "large"])
    parser.add_argument("--vad", type=Path, help="also write the Silero VAD model to this path")
    parser.add_argument("--backend", choices=["ct2", "transformers"], default="ct2")
    parser.add_argument("--quantization", default="float16")
    args = parser.parse_args()
    for size in args.sizes:
        started = time.perf_counter()
        path = fetch(size, args.backend, args.quantization)
        print(f"{size}: ready at {path} in {time.perf_counter() - started:.0f} s", flush=True)
    if args.vad:
        print(f"vad: ready at {fetch_vad(args.vad)}", flush=True)


if __name__ == "__main__":
    main()
