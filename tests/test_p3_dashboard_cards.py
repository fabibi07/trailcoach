"""Tests de contrato API para las tarjetas P3 del dashboard."""

from contextlib import contextmanager
from datetime import datetime

import pytest

from trailcoach.db.models import (
    Activity,
    ActivityLoad,
    ActivitySourceMetric,
    Athlete,
    SourceActivity,
)


@pytest.fixture
def client(db, monkeypatch):
    # TestClient importa httpx; se carga aquí (no en el módulo) para no romper
    # el guardián de arquitectura que verifica que el core no use red.
    from fastapi.testclient import TestClient

    from trailcoach.api.main import app

    @contextmanager
    def fake_get_db():
        yield db

    monkeypatch.setattr("trailcoach.api.views.get_db", fake_get_db)
    monkeypatch.setattr("trailcoach.api.main.get_db", fake_get_db)
    return TestClient(app), db


def _seed(db, day: datetime, native: float, primary: float, aerobic: float, anaerobic: float):
    athlete = db.query(Athlete).first()
    if athlete is None:
        athlete = Athlete(display_name="Test")
        db.add(athlete)
        db.flush()
    a = Activity(
        athlete_id=athlete.id,
        start_time_utc=day,
        sport="running",
        primary_source="garmin_connect",
        data_quality="authoritative",
    )
    db.add(a)
    db.flush()
    sa = SourceActivity(
        athlete_id=athlete.id,
        source="garmin_connect",
        source_activity_id=f"src-{a.id}",
        start_time_utc=day,
        canonical_activity_id=a.id,
    )
    db.add(sa)
    db.flush()
    kw = {"activity_id": a.id, "source_activity_id": sa.id, "source": "garmin_connect"}
    db.add(ActivitySourceMetric(**kw, metric="training_load_native", value=native))
    db.add(ActivitySourceMetric(**kw, metric="aerobic_training_effect", value=aerobic))
    db.add(ActivitySourceMetric(**kw, metric="anaerobic_training_effect", value=anaerobic))
    db.add(
        ActivityLoad(
            activity_id=a.id, method="rTSS", value=primary, is_primary=True, model_version="test"
        )
    )
    db.flush()
    return a


def test_load_comparison_agrupa_por_semana(client):
    client_tc, db = client
    _seed(db, datetime(2026, 11, 30, 10), 100.0, 80.0, 3.0, 1.0)
    _seed(db, datetime(2026, 12, 2, 10), 50.0, 40.0, 2.0, 0.5)

    r = client_tc.get("/v1/load-comparison?weeks=8")

    assert r.status_code == 200
    rows = r.json()
    assert len(rows) == 1
    assert rows[0]["week"].startswith("2026-W")
    assert rows[0]["garmin_load"] == 150.0
    assert rows[0]["trailcoach_load"] == 120.0
    assert rows[0]["activities"] == 2


def test_training_effect_promedia_por_semana(client):
    client_tc, db = client
    _seed(db, datetime(2026, 11, 30, 10), 100.0, 80.0, 3.0, 1.0)
    _seed(db, datetime(2026, 12, 2, 10), 50.0, 40.0, 2.0, 0.0)

    r = client_tc.get("/v1/training-effect?weeks=8")

    assert r.status_code == 200
    rows = r.json()
    assert len(rows) == 1
    assert rows[0]["aerobic_avg"] == 2.5
    assert rows[0]["aerobic_max"] == 3.0
    assert rows[0]["anaerobic_avg"] == 0.5
    assert rows[0]["sessions"] == 2


def test_training_effect_ignora_fuente_no_primaria(client):
    client_tc, db = client
    a = _seed(db, datetime(2026, 11, 30, 10), 100.0, 80.0, 3.0, 1.0)
    other = SourceActivity(
        athlete_id=a.athlete_id,
        source="otra_fuente",
        source_activity_id=f"otra-{a.id}",
        start_time_utc=a.start_time_utc,
        canonical_activity_id=a.id,
    )
    db.add(other)
    db.flush()
    db.add(
        ActivitySourceMetric(
            activity_id=a.id,
            source_activity_id=other.id,
            source="otra_fuente",
            metric="aerobic_training_effect",
            value=5.0,
        )
    )
    db.flush()

    rows = client_tc.get("/v1/training-effect?weeks=8").json()

    assert rows[0]["aerobic_avg"] == 3.0


def test_recovery_incluye_respiracion(client):
    from datetime import date

    from trailcoach.db.models import WellnessDaily, WellnessSourceMetric

    client_tc, db = client
    athlete = Athlete(display_name="Test")
    db.add(athlete)
    db.flush()
    today = date.today()
    db.add(
        WellnessDaily(
            athlete_id=athlete.id, date=today, source="garmin_connect", data_quality="authoritative"
        )
    )
    db.add(
        WellnessSourceMetric(
            athlete_id=athlete.id,
            date=today,
            source="garmin_connect",
            metric="sleep_avg_respiration_brpm",
            value=14.5,
        )
    )
    db.flush()

    r = client_tc.get("/v1/recovery?days=7")

    assert r.status_code == 200
    series = r.json()["series"]
    assert series[-1]["respiration_sleep_brpm"] == 14.5
