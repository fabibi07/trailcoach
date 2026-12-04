"""Tests de P4: estado del atleta (ACWR, Foster, readiness, enfermedad)."""

from datetime import date

from trailcoach.training.recovery import recovery_insights
from trailcoach.training.state import acwr, acwr_zone, foster, readiness


def test_acwr_ratio_y_zonas():
    # 400 en 7 días vs 1200 en 28 días (300/semana) => 1.33
    assert acwr(400.0, 1200.0) == 1.33
    assert acwr_zone(1.33) == "high"
    assert acwr_zone(1.6) == "danger"
    assert acwr_zone(1.0) == "sweet_spot"
    assert acwr_zone(0.5) == "low"
    assert acwr(100.0, 0.0) is None
    assert acwr(None, 100.0) is None


def test_foster_monotonia_y_strain():
    # Semana uniforme: monotonía alta; semana variada: baja.
    uniforme = foster([100.0, 105.0, 100.0, 102.0, 100.0, 103.0, 100.0])
    variada = foster([0.0, 150.0, 0.0, 150.0, 0.0, 150.0, 0.0])
    assert uniforme["monotony"] > variada["monotony"]
    assert uniforme["strain"] > 0
    assert foster([100.0])["monotony"] is None
    # Semana perfectamente uniforme: desviación 0, monotonía no calculable.
    assert foster([100.0] * 7)["monotony"] is None
    assert foster([0.0] * 7)["monotony"] is None


def test_readiness_alto_y_bajo():
    alto = readiness(hrv_ms=60.0, hrv_low=40.0, hrv_high=55.0, sleep_h=8.5, tsb=5.0)
    bajo = readiness(hrv_ms=30.0, hrv_low=40.0, hrv_high=55.0, sleep_h=5.5, tsb=-35.0)
    assert alto["score"] >= 75 and alto["label"] == "listo"
    assert bajo["score"] <= 35 and bajo["label"] == "descansar"


def test_readiness_sin_datos_no_inventa():
    assert readiness(None, None, None, None, None)["score"] is None
    parcial = readiness(hrv_ms=None, hrv_low=None, hrv_high=None, sleep_h=8.0, tsb=None)
    assert parcial["score"] is not None


def _day(d: str, **kw):
    base = {
        "date": d,
        "resting_hr": 52.0,
        "hrv_ms": 45.0,
        "hrv_baseline_low_ms": 40.0,
        "hrv_baseline_high_ms": 55.0,
        "sleep_h": 7.5,
        "sleep_score": 80,
        "respiration_sleep_brpm": 14.0,
    }
    base.update(kw)
    return base


def test_insight_enfermedad_combinando_senales():
    series = [_day(f"2026-11-{i:02d}") for i in range(1, 12)]
    series.append(_day("2026-11-12", hrv_ms=30.0, resting_hr=60.0, respiration_sleep_brpm=17.0))
    kinds = {(i.kind, i.level) for i in recovery_insights(series, date(2026, 11, 12))}
    assert ("illness", "alert") in kinds


def test_insight_respiracion_aislada_sin_enfermedad():
    series = [_day(f"2026-11-{i:02d}") for i in range(1, 12)]
    series.append(_day("2026-11-12", respiration_sleep_brpm=17.0))
    insights = recovery_insights(series, date(2026, 11, 12))
    kinds = {(i.kind, i.level) for i in insights}
    assert ("respiration", "warn") in kinds
    assert ("illness", "alert") not in kinds


def test_sin_insight_enfermedad_con_datos_normales():
    series = [_day(f"2026-11-{i:02d}") for i in range(1, 13)]
    kinds = {(i.kind, i.level) for i in recovery_insights(series, date(2026, 11, 12))}
    assert ("illness", "alert") not in kinds
    assert ("respiration", "warn") not in kinds
