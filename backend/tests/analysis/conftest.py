"""Analysis test setup: pYIN is slow to compile on first use, so tests use a
fake voicing check unless marked ``pyin``."""

import pytest


@pytest.fixture(autouse=True)
def fake_pyin(request, monkeypatch):
    if request.node.get_closest_marker("pyin"):
        return
    from analysis import hesitations

    monkeypatch.setattr(hesitations, "pyin_voicing", lambda samples: 0.0)
