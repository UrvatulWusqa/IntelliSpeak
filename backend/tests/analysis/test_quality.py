"""Quality check, VAD (spec 6.3), transcript clean-up and padding (6.4)."""

from types import SimpleNamespace

import numpy as np
import pytest

from analysis.pipeline import PipelineError, run_pipeline
from analysis.quality import check_quality
from analysis.transcribe import Transcriber
from analysis.transcript import Transcript, collapse_loops
from analysis.vad import FRAME, SileroVad, SpeechMap, model_path, speech_mask

SR = 16_000
rng = np.random.default_rng(7)


def tone(seconds, level=0.1, freq=220):
    t = np.arange(int(seconds * SR)) / SR
    return (level * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def speech_map(samples, speech_frames):
    frames = int(np.ceil(len(samples) / FRAME))
    mask = np.zeros(frames, dtype=bool)
    mask[speech_frames] = True
    return SpeechMap(probs=mask.astype(np.float32), mask=mask)


def talk(speech_s=40.0, pause_s=10.0, level=0.1, noise=0.0005):
    """Speech-like tone then a pause with a little noise; VAD marks the tone."""
    x = np.concatenate([tone(speech_s, level), np.zeros(int(pause_s * SR), np.float32)])
    x += (rng.standard_normal(len(x)) * noise).astype(np.float32)
    return x, speech_map(x, slice(0, int(speech_s * SR / FRAME)))


# -- quality rules ---------------------------------------------------------------

def test_clean_long_speech_is_high_confidence():
    x, sp = talk()
    q = check_quality(x, sp)
    assert q.error is None and q.warnings == [] and q.confidence == "high"
    assert q.speech_ratio == pytest.approx(0.8, abs=0.01)
    assert q.loudness_dbfs == pytest.approx(-23.0, abs=0.5)  # RMS of a 0.1 sine
    assert q.snr_db > 30
    assert set(q.to_dict()) == {"confidence", "warnings", "speech_ratio", "speech_s", "snr_db", "loudness_dbfs",
                                "clipping_ratio"}


def test_too_little_speech_is_no_speech():
    x, sp = talk(speech_s=4.0, pause_s=10.0)  # under 5 s
    assert check_quality(x, sp).error == "no_speech"
    x, sp = talk(speech_s=6.0, pause_s=60.0)  # under 10%
    assert check_quality(x, sp).error == "no_speech"
    empty = np.zeros(0, np.float32)
    assert check_quality(empty, speech_map(empty, slice(0, 0))).error == "no_speech"


def test_quiet_speech_is_too_quiet():
    x, sp = talk(level=0.005, noise=0.00001)
    q = check_quality(x, sp)
    assert q.error == "audio_too_quiet" and q.loudness_dbfs < -45


def test_warnings_lower_the_confidence():
    x, sp = talk(speech_s=20.0, pause_s=5.0)
    assert check_quality(x, sp).warnings == ["short"]
    assert check_quality(x, sp).confidence == "medium"
    noisy, sp = talk(noise=0.05)
    assert "noisy" in check_quality(noisy, sp).warnings
    clipped, sp = talk(level=2.0)
    clipped = np.clip(clipped, -1, 1)
    q = check_quality(clipped, sp)
    assert "clipped" in q.warnings and q.clipping_ratio > 0.01
    loud_short_noisy = np.clip(talk(speech_s=20, level=2.0, noise=0.5)[0], -1, 1)
    q = check_quality(loud_short_noisy, talk(speech_s=20)[1])
    assert len(q.warnings) >= 2 and q.confidence == "low"


def test_no_pauses_uses_the_quietest_frames_as_the_noise_floor():
    x = tone(30) + (rng.standard_normal(30 * SR) * 0.001).astype(np.float32)
    q = check_quality(x, speech_map(x, slice(None)))
    assert q.snr_db is not None and q.error is None


# -- VAD ----------------------------------------------------------------------------

def test_speech_mask_hysteresis_bridges_gaps_and_drops_blips():
    probs = np.array([0.1] * 5 + [0.9] * 10 + [0.4] * 3 + [0.2] * 2 + [0.9] * 10 + [0.1] * 10 + [0.8] * 3 + [0.1] * 5)
    mask = speech_mask(probs)
    # 0.4 stays speech (above the 0.35 off threshold); the 2-frame dip is bridged; the 3-frame blip is dropped
    assert mask[4:31].all() and not mask[:4].any()
    assert not mask[40:].any()


needs_model = pytest.mark.skipif(not model_path().exists(),
                                 reason="run python analysis/dev/fetch_models.py --vad analysis/dev/models/silero_vad.onnx")


@needs_model
def test_silero_finds_no_speech_in_silence_or_noise_and_speech_regions_are_seconds():
    vad = SileroVad()
    assert not vad.speech(np.zeros(5 * SR, np.float32)).mask.any()
    assert not vad.speech((rng.standard_normal(5 * SR) * 0.05).astype(np.float32)).mask.any()
    sp = vad.speech(np.zeros(SR // 3, np.float32))
    assert len(sp.probs) == int(np.ceil(SR / 3 / FRAME)) and sp.regions() == []


@needs_model
def test_silero_on_a_real_clip_if_present():
    from pathlib import Path

    from analysis.audio import load_wav

    clip = Path(__file__).resolve().parents[2] / "samples" / "fillers.wav"
    if not clip.exists():
        pytest.skip("samples/fillers.wav is not on this machine")
    samples = load_wav(clip)
    sp = SileroVad().speech(samples)
    q = check_quality(samples, sp)
    assert q.error is None and 0.5 < q.speech_ratio < 1.0
    assert all(0 <= s < e <= len(samples) / SR + 0.1 for s, e in sp.regions())


def test_a_missing_vad_model_is_an_internal_error():
    from analysis.vad import VadUnavailable

    with pytest.raises(VadUnavailable):
        SileroVad("does/not/exist.onnx")

    class Broken:
        def speech(self, samples):
            raise VadUnavailable("missing")

    import io

    import soundfile as sf

    buf = io.BytesIO()
    sf.write(buf, tone(8), SR, format="WAV", subtype="PCM_16")
    with pytest.raises(PipelineError) as err:
        run_pipeline(buf.getvalue(), Transcriber(), lambda p, label: None, vad=Broken())
    assert err.value.code == "internal_error" and err.value.retryable


# -- transcript clean-up and padding --------------------------------------------------

def words(tokens, step=0.4):
    return [{"w": t, "s": i * step, "e": i * step + 0.3, "p": 0.9, "kind": "word"} for i, t in enumerate(tokens)]


def test_a_phrase_looping_four_times_keeps_one_copy():
    tokens = ["so", "thank", "you", "for", "watching."] + ["thank", "you", "for", "watching."] * 3 + ["bye"]
    out, dropped = collapse_loops(words(tokens))
    assert [w["w"] for w in out] == ["so", "thank", "you", "for", "watching.", "bye"]
    assert dropped == 12


def test_real_repetitions_are_kept():
    for tokens in (["I", "I", "I", "I", "think"], ["you", "know,", "you", "know,", "you", "know"], ["um"] * 5,
                   ["the", "plan", "the", "plan", "the", "plan", "works"]):
        out, dropped = collapse_loops(words(tokens))
        assert dropped == 0 and len(out) == len(tokens)
    out, dropped = collapse_loops(words(["no"] * 9))
    assert dropped == 8
    out, dropped = collapse_loops(words(["I"] * 7 + ["think"]))  # 7 in a row: a long stutter, kept
    assert dropped == 0


def raw(word, start, end, p=0.9):
    return SimpleNamespace(word=word, start=start, end=end, probability=p)


def test_padding_is_taken_off_every_time():
    t = Transcript.from_words([raw("[UM]", 0.45, 0.9), raw("So", 1.0, 1.3), raw("hi", 0.1, 0.4)],
                              text="", model="m", model_version="v", duration_s=5.0, offset_s=0.5)
    assert [(w["w"], w["s"], w["e"]) for w in t.words] == [("[UM]", 0.0, 0.4), ("So", 0.5, 0.8)]


class FakeModel:
    def __init__(self):
        self.seen = None

    def transcribe(self, audio, **kwargs):
        self.seen = audio
        # the model hears the first word at 0.5 s of the padded audio
        return SimpleNamespace(text="Hello there.", words=[raw("Hello", 0.5, 0.9), raw("there.", 1.0, 1.4)])


def test_the_transcriber_pads_the_audio_and_unshifts_the_words():
    model = FakeModel()
    t = Transcriber(pad_s=0.5, _model=model)
    t.load_ms = 1
    out = t.transcribe(tone(2))
    assert len(model.seen) == int(2.5 * SR) and not model.seen[: SR // 2].any()
    assert [(w["s"], w["e"]) for w in out.words] == [(0.0, 0.4), (0.5, 0.9)]
    assert out.duration_s == 2.0
    plain = Transcriber(_model=FakeModel())
    assert [w["s"] for w in plain.transcribe(tone(2)).words] == [0.5, 1.0]


def test_a_run_taken_back_while_the_ticker_reports_is_re_raised():
    import io
    import time

    import soundfile as sf

    from tests.analysis.test_runner_and_jobs import FakeTranscriber, FakeVad

    class Slow(FakeTranscriber):
        def transcribe(self, samples):
            time.sleep(0.3)
            return super().transcribe(samples)

    class Taken(Exception):
        pass

    def progress(value, label):
        if 20 < value < 60:
            raise Taken()

    buf = io.BytesIO()
    sf.write(buf, tone(8), SR, format="WAV", subtype="PCM_16")
    with pytest.raises(Taken):
        run_pipeline(buf.getvalue(), Slow(), progress, vad=FakeVad(), ticker_interval_s=0.05)


def test_pad_check_compares_matching_words_only():
    from analysis.dev.pad_check import compare

    def t(entries):
        ws = [{"w": w, "s": s, "e": s + 0.2, "p": 0.9, "kind": k} for w, s, k in entries]
        return Transcript(model="m", model_version="v", language="en", duration_s=10, text="", words=ws)

    base = t([("um", 0.02, "filler"), ("hello", 0.5, "word"), ("there", 1.0, "word"), ("friend", 2.0, "word")])
    other = t([("um", 0.0, "filler"), ("hello", 0.52, "word"), ("there", 1.1, "word"), ("pal", 2.0, "word")])
    out = compare(base, other)
    assert out["matched"] == 3 and out["words"] == [4, 4]
    assert out["shift_median_s"] == 0.02 and out["abs_shift_max_s"] == 0.1
    assert out["share_within_50ms"] == round(2 / 3, 3)
    assert out["first_word"][0] == {"kind": "filler", "s": 0.02, "filler": "um"}
    assert out["fillers"] == [1, 1]
