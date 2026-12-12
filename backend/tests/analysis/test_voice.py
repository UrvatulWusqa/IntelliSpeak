"""Pitch and loudness (spec 6.8; tests in 10.1)."""

import numpy as np
import pytest

from analysis import voice
from analysis.vad import FRAME_S, SpeechMap

SR = 16_000


def all_speech(seconds: float) -> SpeechMap:
    n = int(round(seconds / FRAME_S))
    return SpeechMap(probs=np.ones(n, np.float32), mask=np.ones(n, bool))


def glide(f_start: float, f_end: float, seconds: float, amp: float = 0.3) -> np.ndarray:
    """A tone whose frequency moves linearly from f_start to f_end."""
    t = np.arange(int(seconds * SR)) / SR
    freq = f_start + (f_end - f_start) * t / seconds
    return (amp * np.sin(2 * np.pi * np.cumsum(freq) / SR)).astype(np.float32)


def tone(freq: float, seconds: float, amp: float) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def fake_track(f0_values: np.ndarray, prob: float = 0.9):
    """A pyin_track stand-in that returns the given f0 for any chunk."""
    def track(samples):
        frames = 1 + len(samples) // voice.PYIN["hop_length"]
        f0 = np.resize(np.asarray(f0_values, float), frames)
        return f0, np.full(frames, prob)
    return track


# -- pieces ------------------------------------------------------------------------------

def test_chunks_merge_close_regions_and_split_long_ones():
    assert voice.chunks([(0, 1), (1.1, 2), (3, 4)]) == [(0, 2), (3, 4)]
    assert voice.chunks([(0, 70)]) == [(0, 30), (30, 60), (60, 70)]


def test_the_octave_filter_drops_tracking_jumps():
    f0 = np.array([150.0] * 20 + [310.0, 70.0, 160.0])
    times = np.arange(f0.size) * 0.02
    _, kept = voice.stable(times, f0)
    assert 310.0 not in kept and 70.0 not in kept and 160.0 in kept


def test_semitone_range_is_independent_of_voice_height():
    low = np.linspace(100, 150, 200)
    high = low * 2
    assert voice.semitone_range(low) == pytest.approx(voice.semitone_range(high))
    assert voice.semitone_range(low[:10]) is None  # under a second of voiced frames


def test_unvoiced_frames_are_ignored(monkeypatch):
    monkeypatch.setattr(voice, "pyin_track", fake_track([150.0, 160.0], prob=0.2))
    v = voice.analyse(np.zeros(5 * SR, np.float32), all_speech(5))
    assert v.voiced_frames == 0 and v.pitch_variation_hz is None and v.pitch_range_st is None


def test_no_speech_means_no_pitch_or_loudness(monkeypatch):
    monkeypatch.setattr(voice, "pyin_track", fake_track([150.0]))
    silent = SpeechMap(probs=np.zeros(100, np.float32), mask=np.zeros(100, bool))
    v = voice.analyse(np.zeros(3 * SR, np.float32), silent)
    assert v.pitch_range_st is None and v.loudness_variation_db is None and v.loudness_windows == []


# -- loudness -------------------------------------------------------------------------------

def test_known_loudness_steps():
    # 3 s at -20 dB RMS, then 3 s at -30 dB RMS (a sine's RMS is amplitude / sqrt 2)
    amp = lambda db: np.sqrt(2) * 10 ** (db / 20)  # noqa: E731
    y = np.concatenate([tone(200, 3, amp(-20)), tone(200, 3, amp(-30))])
    starts, per_second = voice.loudness_seconds(y, all_speech(6))
    assert per_second == pytest.approx([-20, -20, -20, -30, -30, -30], abs=0.1)
    assert list(starts) == pytest.approx([0, 1, 2, 3, 4, 5])


def test_loudness_uses_speech_frames_only():
    amp = np.sqrt(2) * 10 ** (-20 / 20)
    y = np.concatenate([tone(200, 2, amp), np.zeros(2 * SR, np.float32), tone(200, 2, amp)])
    mask = np.ones(int(round(6 / FRAME_S)), bool)
    mask[int(2 / FRAME_S):int(4 / FRAME_S)] = False
    _, per_second = voice.loudness_seconds(y, SpeechMap(probs=mask.astype(np.float32), mask=mask))
    assert per_second.size == 4 and np.all(np.abs(per_second + 20) < 0.5)


def test_loudness_variation_and_windows_relative_to_the_median(monkeypatch):
    monkeypatch.setattr(voice, "pyin_track", fake_track([150.0]))
    amp = lambda db: np.sqrt(2) * 10 ** (db / 20)  # noqa: E731
    y = np.concatenate([tone(200, 30, amp(-20)), tone(200, 30, amp(-30))])
    v = voice.analyse(y, all_speech(60))
    assert v.loudness_variation_db == pytest.approx(10, abs=0.2)
    assert [(w["s"], w["e"]) for w in v.loudness_windows] == [(0, 20), (10, 30), (20, 40), (30, 50), (40, 60)]
    rel = [w["rel_db"] for w in v.loudness_windows]
    assert rel[0] > 4 and rel[-1] < -4  # louder first half, quieter second half


# -- pitch with pYIN --------------------------------------------------------------------------

@pytest.mark.pyin
def test_a_120_to_180_hz_glide_gives_the_expected_hz_and_semitones():
    y = glide(120, 180, 4)
    v = voice.analyse(y, all_speech(4))
    # f0 spread evenly over 120..180 Hz: std = 60 / sqrt(12); p10 = 126, p90 = 174
    assert v.pitch_variation_hz == pytest.approx(60 / np.sqrt(12), rel=0.05)
    assert v.pitch_range_st == pytest.approx(12 * np.log2(174 / 126), rel=0.05)
    assert v.pitch_median_hz == pytest.approx(150, rel=0.05)


@pytest.mark.pyin
def test_a_steady_tone_has_almost_no_pitch_variation():
    v = voice.analyse(tone(150, 3, 0.3), all_speech(3))
    assert v.pitch_variation_hz < 2 and v.pitch_range_st < 0.3


def test_pitch_windows_cover_the_talk(monkeypatch):
    monkeypatch.setattr(voice, "pyin_track", fake_track(np.linspace(140, 160, 50)))
    v = voice.analyse(np.zeros(100 * SR, np.float32) + 0.01, all_speech(100))
    assert [(w["s"], w["e"]) for w in v.pitch_windows] == [(0, 45), (15, 60), (30, 75), (45, 90), (55, 100)]
    assert all(w["range_st"] is not None for w in v.pitch_windows)
    short = voice.analyse(np.zeros(20 * SR, np.float32) + 0.01, all_speech(20))
    assert [(w["s"], w["e"]) for w in short.pitch_windows] == [(0, 20)]


def test_as_measures_labels_the_voice_metrics(monkeypatch):
    monkeypatch.setattr(voice, "pyin_track", fake_track(np.linspace(140, 160, 50)))
    out = voice.as_measures(voice.analyse(tone(200, 10, 0.1), all_speech(10)))
    assert {k: (m["unit"], m["label"]) for k, m in out["metrics"].items()} == {
        "pitch_variation": ("Hz", "measured"), "pitch_range": ("semitones", "measured"),
        "loudness_variation": ("dB", "measured")}
    assert out["metrics"]["pitch_range"]["value"] is not None


# -- voices from deep to high (speech-v1.2) ------------------------------------------------

def speech_like(base_hz: float, seconds: float = 12.0, seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """A harmonic voice with vowel formants, 0.22 s syllables, phrase declination
    (+3 to -2 semitones) and an accent (+3) on one syllable in four; returns the
    samples and the true pitch of every voiced sample (NaN elsewhere)."""
    from scipy.signal import lfilter

    rng = np.random.default_rng(seed)
    sr = 16_000
    n = int(seconds * sr)
    st, env = np.full(n, np.nan), np.zeros(n)
    pos = 0.0
    while pos < seconds - 3:
        start, syll = pos, 0
        while pos - start < 2.4:
            a, b = int(pos * sr), int((pos + 0.22) * sr)
            x = np.linspace(0, 1, b - a)
            st[a:b] = 3 - 5 * (pos - start) / 2.4 + (3.0 if syll % 4 == 1 else 0.0) * np.sin(np.pi * x)
            env[a:b] = np.sin(np.pi * x) ** 0.5
            pos, syll = pos + 0.28, syll + 1
        pos += 0.5
    voiced = ~np.isnan(st)
    f0 = base_hz * 2 ** (np.nan_to_num(st) / 12) * (1 + rng.normal(0, 0.005, n))
    phase = 2 * np.pi * np.cumsum(f0) / sr
    src = sum(np.where(k * f0 < 7000, np.sin(k * phase) / k ** 1.2, 0) for k in range(1, int(4000 / base_hz) + 1))
    out = np.zeros(n)
    for f, gain in ((600, 1.0), (1500, 0.6), (2500, 0.3)):
        r = np.exp(-np.pi * 100 / sr)
        out += gain * lfilter([1 - r], [1, -2 * r * np.cos(2 * np.pi * f / sr), r * r], src)
    out = out * env + rng.normal(0, 0.002, n)
    return (0.3 * out / np.abs(out).max()).astype(np.float32), np.where(voiced, f0, np.nan)


@pytest.mark.pyin
@pytest.mark.parametrize("base_hz", [90, 120, 200, 250, 300, 350])
def test_deep_and_high_voices_are_tracked_with_their_full_range(base_hz):
    samples, truth = speech_like(base_hz)
    v = voice.analyse(samples, all_speech(len(samples) / 16_000))
    voiced = truth[np.isfinite(truth)]
    true_range = 12 * np.log2(np.percentile(voiced, 90) / np.percentile(voiced, 10))
    assert v.voiced_frames >= 0.4 * voiced.size / 320  # well above the 50-frame minimum
    assert abs(12 * np.log2(v.pitch_median_hz / np.median(voiced))) < 0.5  # median within half a semitone
    assert abs(v.pitch_range_st - true_range) < 0.6  # a 350 Hz voice's rises above 400 Hz count too
