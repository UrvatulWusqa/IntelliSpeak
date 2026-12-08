"""Analysis test setup: pYIN is slow to compile on first use, so tests use
fakes (nothing voiced) unless marked ``pyin``."""

import numpy as np
import pytest


@pytest.fixture(autouse=True)
def fake_pyin(request, monkeypatch):
    if request.node.get_closest_marker("pyin"):
        return
    from analysis import hesitations, voice

    def unvoiced(samples):
        frames = 1 + len(samples) // voice.PYIN["hop_length"]
        return np.full(frames, np.nan), np.zeros(frames)

    monkeypatch.setattr(hesitations, "pyin_voicing", lambda samples: 0.0)
    monkeypatch.setattr(voice, "pyin_track", unvoiced)
