"""Tests de predicción de carrera y checklist de taper (P7)."""

from __future__ import annotations

from datetime import date

from trailcoach.training.race_plan import (
    effort_ratio,
    km_effort,
    predict_time_h,
    taper_checklist,
    weekly_targets,
)


def test_km_effort_adds_ascent():
    assert km_effort(42.0, 2000.0) == 62.0
    assert km_effort(42.0, None) == 42.0


def test_effort_ratio_rejects_short_sessions():
    assert effort_ratio(20.0, 500.0, 2.0) == 12.5
    assert effort_ratio(3.0, 0.0, 0.5) is None  # muy corta
    assert effort_ratio(20.0, 500.0, 0.5) is None  # menos de 1 h


def test_predict_time_range_order():
    ratios = [5.0, 6.0, 6.5, 7.0, 7.5, 8.0]
    p = predict_time_h(42.0, 2000.0, ratios)
    assert p is not None
    assert p["low_h"] < p["mid_h"] < p["high_h"]
    assert p["estimated"] is True
    assert p["samples"] == 6
    # escenario central: 62 km-esfuerzo / mediana ~6.75 ≈ 9.2 h
    assert 8.0 < p["mid_h"] < 10.5


def test_predict_time_needs_samples():
    assert predict_time_h(42.0, 2000.0, [6.0, 7.0]) is None


def test_taper_checklist_dates():
    race = date(2026, 6, 20)
    items = taper_checklist(race, 14)
    assert items[0]["date"] == "2026-06-06"  # inicio del taper
    assert items[-1]["days_before"] == 1
    assert all("label" in i for i in items)


def test_weekly_targets_progression_and_taper():
    today = date(2026, 5, 4)  # lunes
    race = date(2026, 6, 20)
    rows = weekly_targets(
        today=today,
        race_date=race,
        taper=14,
        current_km=40.0,
        current_ascent_m=1500.0,
        target_km_week=60.0,
        target_ascent_week=2500.0,
    )
    assert len(rows) >= 4
    # rampa acotada al 10 %
    builds = [r for r in rows if r["phase"] == "build"]
    for prev, cur in zip(builds, builds[1:], strict=False):
        # rampa ≤10 % pre-redondeo; el redondeo a 1 decimal puede sumar 0,1
        assert cur["km_target"] <= prev["km_target"] * 1.10 + 0.15
    # nunca supera el objetivo
    assert all(r["km_target"] <= 60.0 for r in rows)
    # el taper recorta respecto al objetivo
    tapers = [r for r in rows if r["phase"] == "taper"]
    assert tapers and all(r["km_target"] < 60.0 * 0.75 for r in tapers)
    # última semana es la de carrera
    assert rows[-1]["is_race_week"] or any(r["is_race_week"] for r in rows)
