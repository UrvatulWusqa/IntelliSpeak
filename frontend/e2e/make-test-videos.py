"""Makes the synthetic videos the upload check uses (no real people in them).

    backend/.venv/Scripts/python.exe frontend/e2e/make-test-videos.py

Writes to frontend/e2e/fixtures/ (git-ignored): a moving colour pattern with a
tone that stops and starts, in the formats the Upload page takes (each just over
the 2-minute minimum, at a low frame rate so Edge compresses them quickly), plus
a video with no sound, one under 2 minutes and one over 10 minutes.
"""
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

OUT = Path(__file__).resolve().parent / "fixtures"


def frame_image(i: int, width: int, height: int) -> np.ndarray:
    x = np.linspace(0, 255, width, dtype=np.float32)
    y = np.linspace(0, 255, height, dtype=np.float32)[:, None]
    img = np.empty((height, width, 3), dtype=np.uint8)
    img[..., 0] = (x + i * 6) % 256
    img[..., 1] = (y + i * 3) % 256
    img[..., 2] = 128
    bar = (i * 8) % max(1, width - 40)
    img[height // 3: 2 * height // 3, bar: bar + 40] = 255
    return img


def tone(seconds: float, rate: int, channels: int) -> np.ndarray:
    t = np.arange(int(seconds * rate)) / rate
    wave = 0.3 * np.sin(2 * np.pi * (180 + 40 * np.sin(2 * np.pi * 0.5 * t)) * t)
    wave *= (np.floor(t / 0.7) % 3 != 2)  # a pause every third 0.7 s
    pcm = (wave * 32767).astype(np.int16)
    return np.repeat(pcm[None, :], channels, axis=0)


def write(name, *, seconds, size, fps, vcodec, acodec=None, rate=48000, channels=2, pix="yuv420p", options=None):
    width, height = size
    path = OUT / name
    with av.open(str(path), "w") as out:
        v = out.add_stream(vcodec, rate=fps)
        v.width, v.height, v.pix_fmt = width, height, pix
        v.bit_rate = 800_000
        if options:
            v.options = options
        a = None
        if acodec:
            a = out.add_stream(acodec, rate=rate)
            a.layout = "stereo" if channels == 2 else "mono"
            a.bit_rate = 96_000
        for i in range(int(seconds * fps)):
            frame = av.VideoFrame.from_ndarray(frame_image(i, width, height), format="rgb24")
            for packet in v.encode(frame):
                out.mux(packet)
        for packet in v.encode():
            out.mux(packet)
        if a:
            samples = tone(seconds, rate, channels)
            step = 1024
            for start in range(0, samples.shape[1], step):
                chunk = np.ascontiguousarray(samples[:, start:start + step])
                frame = av.AudioFrame.from_ndarray(chunk, format="s16p", layout=a.layout.name)
                frame.sample_rate = rate
                frame.pts = start
                frame.time_base = Fraction(1, rate)
                for packet in a.encode(frame):
                    out.mux(packet)
            for packet in a.encode():
                out.mux(packet)
    print(f"{name}: {path.stat().st_size // 1024} KB")


def main():
    OUT.mkdir(exist_ok=True)
    write("talk-1080p.mp4", seconds=125, size=(1920, 1080), fps=10, vcodec="libx264", acodec="aac",
          options={"preset": "veryfast"})
    write("talk.mov", seconds=122, size=(640, 360), fps=10, vcodec="libx264", acodec="aac",
          options={"preset": "veryfast"})
    write("talk.webm", seconds=122, size=(640, 360), fps=10, vcodec="libvpx", acodec="libopus")
    write("silent.mp4", seconds=125, size=(64, 64), fps=1, vcodec="libx264", options={"preset": "veryfast"})
    write("short.mp4", seconds=90, size=(64, 64), fps=1, vcodec="libx264", acodec="aac", options={"preset": "veryfast"})
    write("eleven-minutes.mp4", seconds=660, size=(64, 64), fps=1, vcodec="libx264", options={"preset": "veryfast"})


if __name__ == "__main__":
    main()
