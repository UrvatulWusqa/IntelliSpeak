"""Audio loading, clip conversion, config, replay, the benchmark helpers, GPU sampler and R2 setup."""

import io
import sys

import numpy as np
import pytest
import soundfile as sf

from analysis.audio import AudioFormatError, duration_s, load_wav
from analysis.config import AnalysisSettings, ConfigError
from analysis.dev import bench, replay
from analysis.dev.to_wav import convert
from analysis.gpu import GpuMemorySampler
from analysis.transcript import Transcript


def wav_bytes(samples, rate=16_000):
    buf = io.BytesIO()
    sf.write(buf, samples, rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def tone(seconds=1.0, rate=16_000, channels=1):
    t = np.arange(int(seconds * rate)) / rate
    wave = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    return wave if channels == 1 else np.stack([wave] * channels, axis=1)


# -- audio ----------------------------------------------------------------------

def test_load_wav_returns_mono_float32():
    samples = load_wav(wav_bytes(tone(2.0)))
    assert samples.dtype == np.float32 and samples.ndim == 1
    assert duration_s(samples) == 2.0
    assert abs(float(np.max(np.abs(samples))) - 0.3) < 0.01


@pytest.mark.parametrize("data, message", [
    (wav_bytes(tone(rate=44_100), 44_100), "16000 Hz"),
    (wav_bytes(tone(channels=2)), "mono"),
    (b"not audio at all", "readable"),
], ids=["44k", "stereo", "garbage"])
def test_load_wav_refuses_other_formats(data, message):
    with pytest.raises(AudioFormatError, match=message):
        load_wav(data)


def test_to_wav_converts_to_16k_mono_and_can_trim(tmp_path):
    src = tmp_path / "source.wav"
    sf.write(src, tone(3.0, 44_100, channels=2), 44_100)
    out = tmp_path / "out.wav"
    assert convert(src, out, max_seconds=2.0) == 2.0
    info = sf.info(out)
    assert (info.samplerate, info.channels, info.subtype) == (16_000, 1, "PCM_16")
    assert len(load_wav(out)) == 32_000


# -- config ---------------------------------------------------------------------

def test_settings_defaults_and_checks():
    s = AnalysisSettings.from_env({"SUPABASE_URL": "https://x.supabase.co/"})
    assert (s.crisper_model, s.crisper_backend, s.device) == ("turbo", "ct2", "cuda")
    assert s.supabase_url == "https://x.supabase.co"
    assert AnalysisSettings.from_env({"R2_ACCOUNT_ID": "abc"}).r2_endpoint == "https://abc.r2.cloudflarestorage.com"
    for env in ({"CRISPER_MODEL": "huge"}, {"CRISPER_BACKEND": "onnx"}, {"ANALYSIS_DEVICE": "tpu"}):
        with pytest.raises(ConfigError):
            AnalysisSettings.from_env(env)
    with pytest.raises(ConfigError):
        s.require_database()
    with pytest.raises(ConfigError):
        s.require_storage()


# -- replay and benchmark helpers ---------------------------------------------------

def sample_transcript(words, duration=10.0):
    entries = [{"w": w, "s": i * 0.5, "e": i * 0.5 + 0.4, "p": 0.9, "kind": k} for i, (w, k) in enumerate(words)]
    return Transcript(model="crisperwhisper-medium", model_version="2.1.0", language="en", duration_s=duration,
                      text=" ".join(w for w, _ in words), words=entries)


def test_replay_reads_a_saved_transcript_and_its_wav(tmp_path):
    t = sample_transcript([("Hello", "word"), ("[um]", "filler"), ("world.", "word")], duration=2.0)
    path = t.save(tmp_path / "clip.medium.json")
    wav = tmp_path / "clip.wav"
    sf.write(wav, tone(2.0), 16_000, subtype="PCM_16")
    report = replay.replay(str(path), wav)
    assert report["summary"]["fillers"] == 1
    assert report["wav_s"] == 2.0 and report["wav_matches"] is True
    assert report["steps"] == {"measure": "built", "voice": "not built yet", "score": "not built yet"}
    assert report["measures"]["fillers"] == "1 (1 certain, 0 likely)"
    assert "events" not in report and "events" in replay.replay(str(path), wav, events=True)
    assert replay.default_wav("2minVideo.medium").name == "2minVideo.wav"


def test_word_agreement_ignores_fillers_case_and_punctuation():
    a = sample_transcript([("So,", "word"), ("[um]", "filler"), ("we", "word"), ("grew.", "word")])
    b = sample_transcript([("so", "word"), ("we", "word"), ("grew", "word")])
    c = sample_transcript([("so", "word"), ("they", "word"), ("left", "word")])
    assert bench.word_agreement(a, b) == 1.0
    assert bench.word_agreement(a, c) < 0.5
    assert bench.word_agreement(sample_transcript([]), sample_transcript([])) == 1.0


def test_markdown_table_formats_cells():
    table = bench.markdown_table([{"model": "medium", "rtf": 0.0512, "gpu_s": 42.25, "peak_mib": None}],
                                 [("model", "Model"), ("rtf", "RTF"), ("gpu_s", "GPU s"), ("peak_mib", "Peak")])
    assert table.splitlines() == ["| Model | RTF | GPU s | Peak |", "| --- | --- | --- | --- |",
                                  "| medium | 0.051 | 42.2 | – |"]


def test_gpu_sampler_is_a_no_op_without_nvml(monkeypatch):
    monkeypatch.setitem(sys.modules, "pynvml", None)
    with GpuMemorySampler() as gpu:
        pass
    assert gpu.available is False and gpu.peak_mib is None


# -- R2 setup ---------------------------------------------------------------------

def test_r2_rules_and_env(tmp_path, monkeypatch):
    from scripts import r2_setup

    cors = r2_setup.cors_rules(["http://localhost:5173"])["CORSRules"][0]
    assert cors["AllowedMethods"] == ["PUT", "GET"] and cors["ExposeHeaders"] == ["ETag"]
    rule = r2_setup.lifecycle_rules()["Rules"][0]
    assert rule["Expiration"] == {"Days": 15}
    assert rule["AbortIncompleteMultipartUpload"] == {"DaysAfterInitiation": 1}
    assert r2_setup.origins_from({"CORS_ORIGINS": "http://a.test/, https://b.test"}) == ["http://a.test", "https://b.test"]
    for value in ("", "*"):
        with pytest.raises(SystemExit):
            r2_setup.origins_from({"CORS_ORIGINS": value})

    env_file = tmp_path / ".env"
    env_file.write_text('# comment\nR2_BUCKET="b1"\nCORS_ORIGINS=http://x.test\nNOT_A_PAIR\n', encoding="utf-8")
    monkeypatch.delenv("R2_BUCKET", raising=False)
    monkeypatch.setenv("CORS_ORIGINS", "http://env.test")
    env = r2_setup.load_env(env_file)
    assert env["R2_BUCKET"] == "b1" and env["CORS_ORIGINS"] == "http://env.test"


# -- filler check ------------------------------------------------------------------

LIST = """FILLER LIST

1. Um

NORMALIZED COUNTS
- um: 2
- like: 1
- you know: 1

SEPARATE REPETITION / FALSE-START CHECKS
- Repeated phrase: “I would, I would”
- Restart: "let me say that again."
"""


def test_filler_check_parses_the_list_and_counts_found_missed_extra():
    from analysis.dev.filler_check import compare, parse_list

    expected, phrases = parse_list(LIST)
    assert expected == {"um": 2, "like": 1, "you know": 1}
    assert phrases == ["I would, I would", "let me say that again."]
    t = sample_transcript([("I", "word"), ("would,", "word"), ("I", "word"), ("would", "word"), ("[um]", "filler"),
                           ("like", "word"), ("I'd", "word"), ("like", "word"), ("[uh]", "filler"), ("th-", "cutoff")])
    report = compare(t, expected, phrases)
    rows = {r["filler"]: r for r in report["rows"]}
    assert (rows["um"]["found"], rows["um"]["missed"], rows["um"]["extra"]) == (1, 1, 0)
    assert (rows["like"]["found"], rows["like"]["extra"]) == (1, 1)
    assert rows["you know"]["missed"] == 1
    assert report["definite"] == {"listed": 2, "found": 1, "missed": 1, "extra": 0}
    assert report["other_fillers_marked"] == ["uh"] and report["cutoffs"] == 1
    assert report["phrases_heard"] == {"I would, I would": True, "let me say that again.": False}
