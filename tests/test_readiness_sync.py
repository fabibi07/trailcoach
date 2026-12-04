"""Tests de componentes de readiness y endpoints de sincronización."""

from __future__ import annotations

from trailcoach.training.state import readiness


def test_readiness_includes_components():
    r = readiness(hrv_ms=55.0, hrv_low=40.0, hrv_high=70.0, sleep_h=7.5, tsb=0.0)
    assert r["score"] is not None
    comp = r["components"]
    assert set(comp) == {"hrv", "sleep", "form"}
    assert comp["hrv"]["weight"] == 0.45
    assert "55" in comp["hrv"]["detail"]
    assert "7.5" in comp["sleep"]["detail"]
    assert comp["form"]["frac"] == 0.6  # TSB 0 → (0+30)/50


def test_readiness_missing_data_reparte_peso():
    # solo sueño presente: igual entrega score y solo ese componente
    r = readiness(hrv_ms=None, hrv_low=None, hrv_high=None, sleep_h=9.0, tsb=None)
    assert r["score"] == 100
    assert set(r["components"]) == {"sleep"}


def test_readiness_sin_datos():
    r = readiness(hrv_ms=None, hrv_low=None, hrv_high=None, sleep_h=None, tsb=None)
    assert r["score"] is None
    assert r["label"] == "sin datos"
    assert r["components"] == {}


def test_sync_status_endpoint_idle():
    # sin haber lanzado sync, el estado es válido y no running
    from fastapi.testclient import TestClient

    from trailcoach.api.main import app

    client = TestClient(app)
    r = client.get("/v1/sync/status")
    assert r.status_code == 200
    body = r.json()
    assert "running" in body
    assert "process" not in body  # nunca exponer el objeto proceso
