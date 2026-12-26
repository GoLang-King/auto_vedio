"""Guard sample alignment and numerical parity of linear-time ducking."""
import numpy as np
import pytest

from storyvision.core.audio.sound_studio_v12 import _moving_average, _smooth_ducking_envelope


@pytest.mark.parametrize("window", [1, 2, 3, 100, 101, 4800, 13440])
def test_moving_average_matches_existing_convolution(window):
    signal = np.random.default_rng(13).random(18000)
    expected = np.convolve(signal, np.ones(window) / window, mode="same")
    np.testing.assert_allclose(_moving_average(signal, window), expected, rtol=1e-10, atol=1e-11)


def test_short_dialogue_keeps_sample_count():
    result = _smooth_ducking_envelope(np.ones((200, 2)) * .05, -10.5)
    assert result.shape == (200,)
    assert np.isfinite(result).all()
