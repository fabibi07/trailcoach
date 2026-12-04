"""Tests sintéticos de P1: continuidad de esfuerzo, tests y diagnóstico de carga."""

from datetime import date, datetime, timezone
from uuid import uuid4

import numpy as np
import polars as pl
import pytest

from trailcoach.core.config import settings
from trailcoach.db.models import Activity, AthleteThreshold
from trailcoach.training.insights import stale_threshold_insight
from trailcoach.training.load import diagnose_activity_load
from trailcoach.training.threshold_estimation import (
    ActivityEvidence,
    _best20_candidates,
    best_gap_20min,
    best_gap_20min_detail,
    detect_lap_test,
    threshold_pace_segments,
)
from trailcoach.training.thresholds import set_threshold, stale_thresholds


def _stream(parts: list[tuple[int, float]]) -> tuple[np.ndarray, np.ndarray]:
    speed = np.concatenate([np.full(n, v, dtype=float) for n, v in parts])
    t = np.arange(len(speed), dtype=float)
    return t, speed


def test_best_gap_descarta_intervalos_con_recuperaciones():
    parts = [(600, 2.6)]
    parts += [(180, 4.0), (120, 2.0)] * 8
    parts += [(600, 2.4)]
    t, speed = _stream(parts)
    assert best_gap_20min(t, speed, speed.copy()) is None


def test_best_gap_acepta_esfuerzo_continuo_y_entrega_evidencia():
    t, speed = _stream([(600, 2.5), (1500, 3.6), (600, 2.4)])
    hr = np.concatenate(
        [
            np.full(600, 135.0),
            np.full(1500, 171.0),
            np.full(600, 145.0),
        ]
    )
    detail = best_gap_20min_detail(t, speed, speed.copy(), hr)
    assert detail is not None
    assert detail.mean == pytest.approx(3.6, abs=0.01)
    assert detail.mean_hr_bpm == pytest.approx(171.0, abs=0.5)
    assert detail.test_detection == "continuous_20min"
    assert detail.effort_fraction >= 0.85
    assert detail.moving_fraction == pytest.approx(1.0)
    assert best_gap_20min(t, speed, speed.copy()) == pytest.approx(detail.mean)


def test_best_gap_clasifica_esfuerzo_continuo_de_30min():
    t, speed = _stream([(1900, 3.5)])
    detail = best_gap_20min_detail(t, speed, speed.copy())
    assert detail is not None
    assert detail.test_detection == "continuous_30min"


def test_best_gap_usa_fc_de_la_segunda_mitad_para_validar_intensidad():
    t, speed = _stream([(600, 2.5), (1500, 3.6), (600, 2.4)])
    hr = np.concatenate(
        [
            np.full(600, 130.0),
            np.full(600, 150.0),
            np.full(900, 175.0),
            np.full(600, 140.0),
        ]
    )
    detail = best_gap_20min_detail(t, speed, speed.copy(), hr)
    assert detail is not None
    assert detail.mean_hr_final_bpm == pytest.approx(175.0, abs=0.5)
    assert detail.mean_hr_final_bpm > (detail.mean_hr_bpm or 0) + 5


def test_best20_asigna_mayor_confianza_a_un_test_confirmado_por_vuelta():
    day = date(2026, 1, 10)

    def ev():
        return ActivityEvidence(
            day=day,
            sport="running",
            best_gap_20min=3.6,
            best_gap_20min_evidence={
                "mean_hr_final_bpm": 171.0,
                "test_detection": "device_lap_20min",
            },
        )

    out = {c.kind: c for c in _best20_candidates(
        date(2026, 1, 1), [ev(), ev(), ev()], reference_lthr=170.0, require_test_validation=True
    )}
    assert out["ftp_pace_mps"].confidence == pytest.approx(0.85)
    assert out["ftp_pace_mps"].evidence["hr_lthr_ratio"] == pytest.approx(171 / 170, abs=0.001)


def test_detect_lap_test_confirma_vuelta_de_20_o_30min():
    assert detect_lap_test(1000, 2200, [(980, 2200)]) == "device_lap_20min"
    assert detect_lap_test(1000, 2200, [(900, 2700)]) == "device_lap_30min"
    assert detect_lap_test(1000, 2200, [(1000, 1400)]) is None


def test_best20_puede_exigir_validacion_de_intensidad_por_fc():
    day = date(2026, 1, 10)

    def ev(mean_hr):
        return ActivityEvidence(
            day=day,
            sport="running",
            best_gap_20min=3.6,
            best_gap_20min_evidence={"mean_hr_bpm": mean_hr},
        )

    acts = [ev(150.0), ev(151.0), ev(149.0)]
    assert _best20_candidates(
        date(2026, 1, 1), acts, reference_lthr=170.0, require_test_validation=True
    ) == []

    acts = [ev(171.0), ev(172.0), ev(170.0)]
    out = {c.kind: c for c in _best20_candidates(
        date(2026, 1, 1), acts, reference_lthr=170.0, require_test_validation=True
    )}
    assert out["ftp_pace_mps"].method == "gap_20min_continuous_x0.95_90d"
    assert out["ftp_pace_mps"].evidence["hr_validated"] is True


def test_best20_acepta_un_test_fuerte_aunque_no_haya_tres_actividades():
    day = date(2026, 1, 10)

    def ev(mean_hr, detection="continuous_20min"):
        return ActivityEvidence(
            day=day,
            sport="running",
            best_gap_20min=3.6,
            best_gap_20min_evidence={
                "mean_hr_final_bpm": mean_hr,
                "test_detection": detection,
            },
        )

    strong = _best20_candidates(
        date(2026, 1, 1), [ev(164.0)], reference_lthr=170.0, require_test_validation=True
    )
    assert any(c.kind == "ftp_pace_mps" for c in strong)

    trail = ev(164.0)
    trail.sport = "trail_running"
    assert _best20_candidates(
        date(2026, 1, 1), [trail], reference_lthr=170.0, require_test_validation=True
    ) == []

    slow_strong = ev(164.0)
    slow_strong.best_gap_20min = 3.0
    fast_weak = ev(155.0)
    fast_weak.best_gap_20min = 3.8
    assert _best20_candidates(
        date(2026, 1, 1),
        [slow_strong, fast_weak],
        reference_lthr=170.0,
        require_test_validation=True,
    ) == []

    weak = _best20_candidates(
        date(2026, 1, 1), [ev(155.0)], reference_lthr=170.0, require_test_validation=True
    )
    assert weak == []


def test_tramos_lthr_rechazan_recuperaciones_aunque_el_pulso_siga_alto():
    t, speed = _stream([(180, 4.0), (120, 2.0)] * 8)
    hr = np.full(len(t), 170.0)
    assert threshold_pace_segments(t, hr, speed, lthr=170) == []

    t2, speed2 = _stream([(900, 3.5)])
    hr2 = np.full(len(t2), 170.0)
    assert threshold_pace_segments(t2, hr2, speed2, lthr=170) == [pytest.approx(3.5)]


def test_stale_thresholds_e_insight(db, monkeypatch):
    athlete_id = uuid4()
    set_threshold(
        db,
        athlete_id,
        "ftp_pace_mps",
        3.0,
        "m/s",
        date(2026, 10, 1),
    )
    rows = stale_thresholds(db, athlete_id, as_of=date(2026, 12, 3), max_age_weeks=6)
    assert [r["kind"] for r in rows] == ["ftp_pace_mps"]
    assert stale_thresholds(db, athlete_id, as_of=date(2026, 12, 3), max_age_weeks=10) == []
    monkeypatch.setattr(settings, "stale_threshold_weeks", 10)
    assert stale_thresholds(db, athlete_id, as_of=date(2026, 12, 3)) == []
    ins = stale_threshold_insight(rows[0])
    assert ins is not None and ins.level == "warn" and "semanas" in ins.message


def _activity() -> Activity:
    return Activity(
        athlete_id=uuid4(),
        start_time_utc=datetime(2024, 3, 6, tzinfo=timezone.utc),
        sport="training",
        primary_source="test",
        duration_elapsed_s=600,
        duration_moving_s=600,
        avg_hr=145,
    )


def test_diagnose_activity_load_explica_falta_de_lthr(tmp_path):
    path = tmp_path / "stream.parquet"
    pl.DataFrame(
        {
            "t_s": np.arange(600, dtype=float),
            "hr_bpm": np.full(600, 145.0),
        }
    ).write_parquet(path)
    thresholds = {
        "hr_max_bpm": AthleteThreshold(kind="hr_max_bpm", value=190, unit="bpm"),
        "resting_hr_bpm": AthleteThreshold(kind="resting_hr_bpm", value=55, unit="bpm"),
    }
    assert diagnose_activity_load(_activity(), path, thresholds) == ["missing_lthr_bpm"]


def test_diagnose_activity_load_explica_archivo_o_canales(tmp_path):
    missing = tmp_path / "missing.parquet"
    assert diagnose_activity_load(_activity(), missing, {}) == ["missing_stream_file"]

    empty = tmp_path / "empty.parquet"
    pl.DataFrame({"t_s": np.arange(10, dtype=float)}).write_parquet(empty)
    activity = _activity()
    activity.avg_hr = None
    assert diagnose_activity_load(activity, empty, {}) == ["no_supported_load_input"]
