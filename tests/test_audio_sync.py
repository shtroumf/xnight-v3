import numpy as np

from app.media import estimate_delay_from_signals


def _bursty_signal(seconds=8.0, sr=16000, seed=1):
    rng = np.random.default_rng(seed)
    n = int(seconds * sr)
    t = np.arange(n) / sr
    # enveloppe avec des creux et des pics nets (simili dialogues/musique)
    env = (0.5 + 0.5 * np.sin(2 * np.pi * 0.7 * t) ** 6) * (0.4 + 0.6 * (rng.random(n // 1600 + 1).repeat(1600)[:n] > 0.35))
    return rng.standard_normal(n).astype("float32") * env.astype("float32")


def test_estimate_delay_positive_when_other_is_late():
    ref = _bursty_signal()
    delay_s = 0.5
    pad = int(delay_s * 16000)
    other = np.concatenate([np.zeros(pad, dtype="float32"), ref[:-pad]])
    res = estimate_delay_from_signals(ref, other, max_delay_s=3.0)
    assert res["ok"] is True
    assert abs(res["delay_s"] - delay_s) <= 0.02
    assert res["confidence"] > 0.5


def test_estimate_delay_negative_when_other_is_early():
    ref = _bursty_signal(seed=2)
    advance_s = 0.3
    pad = int(advance_s * 16000)
    other = np.concatenate([ref[pad:], np.zeros(pad, dtype="float32")])
    res = estimate_delay_from_signals(ref, other, max_delay_s=3.0)
    assert res["ok"] is True
    assert abs(res["delay_s"] + advance_s) <= 0.02
