"""Converts a video or audio file to the WAV the browser will upload (spec 6.2):
16 kHz, mono, 16-bit PCM, levels not normalised.

    python -m analysis.dev.to_wav samples/talk.mp4 [-o samples/talk.wav] [--max-seconds 120]

Uses PyAV (FFmpeg bundled in the wheel), so no FFmpeg install is needed.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import soundfile as sf

SAMPLE_RATE = 16_000


def convert(src: str | Path, dst: str | Path, max_seconds: float | None = None) -> float:
    """Writes ``dst`` and returns its duration in seconds."""
    import av

    chunks: list[np.ndarray] = []
    with av.open(str(src)) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise ValueError("the file has no audio track")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
        for frame in container.decode(stream):
            chunks.extend(out.to_ndarray().reshape(-1) for out in resampler.resample(frame))
        chunks.extend(out.to_ndarray().reshape(-1) for out in resampler.resample(None))
    pcm = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.int16)
    if max_seconds:
        pcm = pcm[: int(max_seconds * SAMPLE_RATE)]
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(dst), pcm.astype(np.int16), SAMPLE_RATE, subtype="PCM_16")
    return round(len(pcm) / SAMPLE_RATE, 2)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("src", type=Path)
    parser.add_argument("-o", "--out", type=Path, help="default: the source path with .wav")
    parser.add_argument("--max-seconds", type=float, help="keep only the first N seconds")
    args = parser.parse_args(argv)
    out = args.out or args.src.with_suffix(".wav")
    if out.resolve() == args.src.resolve():
        parser.error("the output would overwrite the source; pass -o")
    seconds = convert(args.src, out, args.max_seconds)
    print(f"{out}: {seconds:.2f} s, 16 kHz mono 16-bit, {out.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
