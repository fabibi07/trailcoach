"""Tests del motor de segmentos de subida (P6)."""

from __future__ import annotations

import numpy as np

from trailcoach.training.segments import (
    extract_climbs,
    find_repeats_in_activity,
    match_across_activities,
)


def _profile(events: list[tuple[float, float, float]]) -> tuple[np.ndarray, ...]:
    """Construye streams sintéticos 1 Hz desde tramos (dur_s, velocidad m/s, pendiente %)."""
    t: list[float] = []
    dist: list[float] = []
    alt: list[float] = []
    tt = dd = aa = 0.0
    for dur, speed, grade in events:
        steps = int(dur)
        for _ in range(steps):
            tt += 1.0
            dd += speed
            aa += speed * grade / 100.0
            t.append(tt)
            dist.append(dd)
            alt.append(aa)
    return np.array(t), np.array(alt), np.array(dist)


def test_extract_single_climb():
    # 10 min de subida al 10 % a 3 m/s: 1800 m, 180 m D+
    t, alt, dist = _profile([(120, 2.0, 0.0), (600, 3.0, 10.0), (120, 3.0, 0.0)])
    climbs = extract_climbs(t, alt, dist)
    assert len(climbs) == 1
    c = climbs[0]
    assert 1500 < c["distance_m"] < 1900  # type: ignore[operator]
    assert 140 < c["gain_m"] < 200  # type: ignore[operator]
    assert c["vam_mh"] > 800  # type: ignore[operator]
    assert c["mean_grade_pct"] > 6  # type: ignore[operator]


def test_small_bumps_ignored():
    # lomas de 15 s no son segmentos (largo y desnivel insuficientes)
    events = []
    for _ in range(5):
        events += [(15, 3.0, 12.0), (60, 3.0, 0.0)]
    t, alt, dist = _profile(events)
    assert extract_climbs(t, alt, dist) == []


def test_short_dip_does_not_split_climb():
    # cruce llano de 15 s en medio de una subida larga no la parte en dos
    t, alt, dist = _profile(
        [(300, 3.0, 10.0), (15, 3.0, 0.0), (300, 3.0, 10.0)]
    )
    climbs = extract_climbs(t, alt, dist)
    assert len(climbs) == 1


def test_repeats_within_activity():
    # misma cuesta dos veces (entrenamiento de repeticiones) con plano entre medio
    climb = (400, 3.0, 10.0)
    events = [(200, 2.5, 0.0), climb, (300, 3.5, -5.0), climb, (120, 2.5, 0.0)]
    t, alt, dist = _profile(events)
    climbs = extract_climbs(t, alt, dist)
    groups = find_repeats_in_activity(climbs)
    assert len(groups) == 1
    assert len(groups[0]) == 2


def test_match_across_activities_by_signature():
    # la misma subida en dos actividades distintas empareja; una distinta no
    climb = (400, 3.0, 10.0)
    other = (500, 3.0, 6.0)
    t1, a1, d1 = _profile([climb])
    t2, a2, d2 = _profile([(100, 3.0, 0.0), climb])
    t3, a3, d3 = _profile([other])
    c1 = extract_climbs(t1, a1, d1)
    c2 = extract_climbs(t2, a2, d2)
    c3 = extract_climbs(t3, a3, d3)
    matches = match_across_activities({"act1": c1, "act2": c2, "act3": c3})
    assert len(matches) == 1
    m = matches[0]
    assert m["times_repeated"] == 2
    assert m["estimated"] is True
    acts = {e["activity_id"] for e in m["entries"]}  # type: ignore[attr-defined]
    assert acts == {"act1", "act2"}


def test_no_false_match_when_profiles_differ():
    t1, a1, d1 = _profile([(400, 3.0, 10.0)])
    t2, a2, d2 = _profile([(400, 3.0, 14.0)])  # pendiente muy distinta
    matches = match_across_activities(
        {"act1": extract_climbs(t1, a1, d1), "act2": extract_climbs(t2, a2, d2)}
    )
    assert matches == []


def test_mean_hr_recorded():
    t, alt, dist = _profile([(400, 3.0, 10.0)])
    hr = np.full_like(t, 160.0)
    climbs = extract_climbs(t, alt, dist, hr)
    assert climbs[0]["mean_hr_bpm"] == 160.0
