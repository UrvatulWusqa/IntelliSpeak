"""Downloads CrisperWhisper weights and converts them for CTranslate2, at image
build time, so a cold start never downloads anything (spec 7.2).

    python analysis/dev/fetch_models.py --backend ct2 medium [turbo large]

Standalone on purpose (no imports from the analysis package): the Dockerfile
runs it before the package code is copied, so code changes don't rebuild the
model layers. Weights go to HF_HOME, converted models to CRISPERWHISPER_CACHE.
"""

from __future__ import annotations

import argparse
import time


def fetch(size: str, backend: str, quantization: str) -> str:
    from crisperwhisper.model import resolve_model_id

    model_id = resolve_model_id(size)
    if backend == "ct2":
        from crisperwhisper.converter import ensure_ct2_model

        return str(ensure_ct2_model(model_id, quantization=quantization))
    from huggingface_hub import snapshot_download

    return snapshot_download(model_id)


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch CrisperWhisper models for the image.")
    parser.add_argument("sizes", nargs="+", choices=["small", "medium", "turbo", "large"])
    parser.add_argument("--backend", choices=["ct2", "transformers"], default="ct2")
    parser.add_argument("--quantization", default="float16")
    args = parser.parse_args()
    for size in args.sizes:
        started = time.perf_counter()
        path = fetch(size, args.backend, args.quantization)
        print(f"{size}: ready at {path} in {time.perf_counter() - started:.0f} s", flush=True)


if __name__ == "__main__":
    main()
