"""Tests de las correcciones del QA externo (Codex) sobre la rama actual."""

from __future__ import annotations

from datetime import date

import pytest

from trailcoach.db.models import Athlete, AthleteThreshold
from trailcoach.training.thresholds import set_threshold


def _athlete(db) -> Athlete:
    a = Athlete(display_name="Test", sex="M")
    db.add(a)
    db.flush()
    return a


def test_set_threshold_upsert_misma_fecha(db):
    """Misma fecha efectiva: actualiza en vez de violar la restricción única."""
    a = _athlete(db)
    d = date(2026, 1, 10)
    set_threshold(db, a.id, "lthr_bpm", 165.0, "bpm", d, source="manual")
    db.commit()
    # segunda escritura en la misma fecha no debe explotar ni duplicar
    t2 = set_threshold(db, a.id, "lthr_bpm", 168.0, "bpm", d, source="manual")
    db.commit()
    rows = db.query(AthleteThreshold).filter_by(athlete_id=a.id, kind="lthr_bpm").all()
    assert len(rows) == 1
    assert float(t2.value) == 168.0


def test_set_threshold_manual_nunca_pisado_por_auto(db):
    """Un umbral manual no se sobrescribe con uno derivado/dispositivo."""
    a = _athlete(db)
    d = date(2026, 1, 10)
    set_threshold(db, a.id, "lthr_bpm", 165.0, "bpm", d, source="manual")
    t2 = set_threshold(db, a.id, "lthr_bpm", 150.0, "bpm", d, source="derived")
    assert float(t2.value) == 165.0  # se mantiene el manual
    assert t2.source == "manual"


def test_set_threshold_auto_si_actualiza_auto(db):
    """Lo automático sí se actualiza a sí mismo (idempotencia del pipeline)."""
    a = _athlete(db)
    d = date(2026, 1, 10)
    set_threshold(db, a.id, "ftp_pace_mps", 3.0, "m/s", d, source="derived")
    t2 = set_threshold(db, a.id, "ftp_pace_mps", 3.2, "m/s", d, source="derived")
    assert float(t2.value) == 3.2


def test_timeseries_max_points_validado():
    """max_points=0 o negativo debe ser rechazado con 422, no dividir por cero."""
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from trailcoach.api.main import app

    client = TestClient(app)
    # la actividad no existe, pero la validación del parámetro ocurre antes
    r = client.get("/v1/activities/00000000-0000-0000-0000-000000000000/timeseries?max_points=0")
    assert r.status_code == 422
    r = client.get("/v1/activities/00000000-0000-0000-0000-000000000000/timeseries?max_points=-5")
    assert r.status_code == 422


def test_serve_host_default_local():
    """El servidor no debe exponerse en la red por defecto (datos de salud)."""
    from trailcoach.cli.main import serve

    host_param = next(p for p in serve.params if p.name == "host")
    assert host_param.default == "127.0.0.1"
