"""Tests de P5: métricas de trail (subida/bajada, VAM, excéntrica)."""

import numpy as np

from trailcoach.training.trail import best_vam, climb_split, eccentric_load_estimate


def _profile():
    # 20 min: 10 min subiendo 10 %, 10 min bajando -10 %, a 100 m/min de avance.
    t = np.arange(0, 1200, 5.0)
    dist = t / 60 * 100.0
    alt = np.where(t < 600, t / 60 * 10.0 + 500.0, 500.0 + 100.0 - (t - 600) / 60 * 10.0)
    return t, alt, dist


def test_climb_split_separa_subida_y_bajada():
    t, alt, dist = _profile()
    out = climb_split(t, alt, dist)
    assert out["up_time_s"] > 400
    assert out["down_time_s"] > 400
    assert out["ascent_on_up_m"] > 50
    assert out["descent_on_down_m"] > 50
    # llano casi nulo en este perfil
    assert out["flat_time_s"] < out["up_time_s"]


def test_best_vam():
    t, alt, dist = _profile()
    vam = best_vam(t, alt)
    # 10 m/min de subida = 600 m/h
    assert vam is not None and 500 <= vam <= 700
    assert best_vam(t[:10], alt[:10]) is None


def test_eccentric_load_estimada():
    assert eccentric_load_estimate(600.0, 3600.0) == 600.0
    assert eccentric_load_estimate(None, 3600.0) is None
    assert eccentric_load_estimate(600.0, 0) is None
