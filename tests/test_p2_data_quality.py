"""Tests sintéticos de P2: validación de calidad de streams normalizados."""

import pytest
from fit_builder import SyntheticActivity, build_fit

from trailcoach.db.models import (
    Activity,
    ActivityInterval,
    ActivityStreamSet,
    Athlete,
    AthleteSourceAccount,
    RawFile,
    SourceActivity,
)
from trailcoach.ingest.orchestrator import IngestionOrchestrator
from trailcoach.ingest.quality import assess_stream_rows, merge_quality_flags
from trailcoach.ingest.reprocess import backfill_stream_quality
from trailcoach.sources.garmin_fit import GarminFitProvider


def rows(duration: int = 1200, hr: float = 150.0, speed: float = 3.0):
    return [
        {
            "t_s": float(i),
            "elapsed_s": float(i),
            "distance_m": float(i * 3),
            "lat": -33.0 + i * 0.000001,
            "lon": -70.0,
            "altitude_m": 500.0,
            "speed_mps": speed,
            "hr_bpm": hr,
            "cadence_spm": 170.0,
        }
        for i in range(duration)
    ]


def test_stream_limpio_queda_authoritative():
    result = assess_stream_rows(rows())
    assert result.data_quality == "authoritative"
    assert result.flags == []
    assert result.gap_summary["quality_version"] == "p2.1"


def test_detecta_y_corrige_pulsos_imposibles():
    data = rows()
    for i in (100, 300, 500):
        data[i]["hr_bpm"] = 248.0
    result = assess_stream_rows(data)
    assert "hr_spikes" in result.flags
    assert result.data_quality == "degraded"
    assert result.rows[100]["hr_bpm"] is None
    assert result.gap_summary["heart_rate"]["out_of_range_corrected"] == 3


def test_detecta_picos_aislados_de_pulso():
    data = rows()
    for i in (200, 500):
        data[i]["hr_bpm"] = 190.0
    result = assess_stream_rows(data)
    assert "hr_spikes" in result.flags
    assert result.gap_summary["heart_rate"]["isolated_spikes"] == 2


def test_no_marca_un_cambio_rapido_sostenido_como_pico():
    data = rows()
    for row in data[400:]:
        row["hr_bpm"] = 175.0
    result = assess_stream_rows(data)
    assert "hr_spikes" not in result.flags


def test_detecta_saltos_gps_por_aceleracion_y_velocidad():
    data = rows(duration=900)
    for i in (100, 101, 102, 300, 301, 302):
        data[i]["speed_mps"] = 8.8
    result = assess_stream_rows(data)
    assert "gps_jumps" in result.flags
    assert result.rows[100]["speed_mps"] is None
    assert result.gap_summary["gps_speed"]["impossible_corrected"] == 6


def test_velocidad_imposible_depende_del_deporte():
    data = rows(duration=400, speed=6.0)
    running = assess_stream_rows([dict(r) for r in data], sport="running")
    walking = assess_stream_rows([dict(r) for r in data], sport="walking")
    assert running.gap_summary["gps_speed"]["corrected"] == 0
    assert walking.gap_summary["gps_speed"]["corrected"] == 400
    assert "gps_jumps" in walking.flags


def test_detecta_pausa_larga_sin_degradar_calidad():
    data = rows(duration=900)
    for row in data[400:]:
        row["t_s"] += 420.0
        row["elapsed_s"] += 420.0
    result = assess_stream_rows(data)
    assert result.flags == ["long_pause"]
    assert result.data_quality == "authoritative"
    assert result.gap_summary["time_gaps"]["longest_s"] == 421.0


def test_detecta_cadence_lock_cuando_fc_copia_cadena():
    data = []
    for i in range(900):
        cadence = 168.0 + (i % 60) * 0.15
        data.append(
            {
                "t_s": float(i),
                "speed_mps": 3.0,
                "hr_bpm": cadence + 1.0,
                "cadence_spm": cadence,
            }
        )
    result = assess_stream_rows(data)
    assert "possible_cadence_lock" in result.flags
    assert result.data_quality == "degraded"
    assert result.gap_summary["cadence_lock"]["suspected"] is True


def test_detecta_episodio_parcial_de_cadence_lock():
    data = []
    for i in range(1000):
        if i < 600:
            cadence = 170.0 + (i % 30) * 0.2
            hr = 145.0 + i * 0.005
        else:
            cadence = 168.0 + ((i - 600) % 40) * 0.15
            hr = cadence + 1.0
        data.append({"t_s": float(i), "speed_mps": 3.0, "hr_bpm": hr, "cadence_spm": cadence})
    result = assess_stream_rows(data)
    assert result.gap_summary["cadence_lock"]["episode_suspected"] is True
    assert "possible_cadence_lock" in result.flags


def test_no_confunde_carrera_normal_con_cadence_lock():
    data = []
    for i in range(900):
        cadence = 170.0 + (i % 30) * 0.2
        hr = 145.0 + min(i / 120.0, 8.0)
        data.append(
            {
                "t_s": float(i),
                "speed_mps": 3.0,
                "hr_bpm": hr,
                "cadence_spm": cadence,
            }
        )
    result = assess_stream_rows(data)
    assert "possible_cadence_lock" not in result.flags


def test_merge_quality_flags_sin_duplicados():
    assert merge_quality_flags(["a", "b"], ["b", "c"]) == ["a", "b", "c"]


@pytest.fixture
def fit_account(db, tmp_path):
    fit_dir = tmp_path / "fit"
    fit_dir.mkdir()
    athlete = Athlete(display_name="Atleta P2")
    db.add(athlete)
    db.flush()
    account = AthleteSourceAccount(
        athlete_id=athlete.id,
        source="garmin_fit",
        auth_json={"import_dir": str(fit_dir)},
    )
    db.add(account)
    db.flush()
    return account, fit_dir


def test_ingesta_guarda_gap_summary_y_flags_de_huso(db, fit_account):
    account, fit_dir = fit_account
    (fit_dir / "run.fit").write_bytes(build_fit(SyntheticActivity()))
    summary = IngestionOrchestrator(db).run(account, GarminFitProvider())

    assert summary.created == 1
    activity = db.query(Activity).one()
    assert activity.quality_flags == []
    assert activity.tz == "UTC-03:00"
    stream_set = db.query(ActivityStreamSet).one()
    assert stream_set.gap_summary["quality_version"] == "p2.1"
    assert stream_set.gap_summary["time_gaps"]["count"] == 0


def test_reimportacion_editada_actualiza_normalizado_sin_tocar_raw_antiguo(db, fit_account):
    account, fit_dir = fit_account
    path = fit_dir / "run.fit"
    original = build_fit(SyntheticActivity(distance_m=6000.0, hr_end=160))
    path.write_bytes(original)
    orchestrator = IngestionOrchestrator(db)
    first = orchestrator.run(account, GarminFitProvider())
    assert first.created == 1
    canonical_id = db.query(Activity).one().id

    edited = build_fit(SyntheticActivity(distance_m=7000.0, hr_end=165))
    assert edited != original
    path.write_bytes(edited)
    second = orchestrator.run(account, GarminFitProvider())
    db.commit()

    assert second.reimported == 1 and second.created == 0
    assert db.query(Activity).count() == 1
    assert db.query(SourceActivity).count() == 1
    assert db.query(RawFile).count() == 2  # ambos RAW coexisten; ninguno se sobrescribe
    activity = db.query(Activity).one()
    source = db.query(SourceActivity).one()
    assert activity.id == canonical_id
    assert activity.distance_m == pytest.approx(7000.0)
    assert source.distance_m == pytest.approx(7000.0)
    assert db.query(ActivityInterval).count() == 1
    assert db.query(ActivityStreamSet).count() == 1
    assert source.provenance["reimport_reason"] == "content_changed"
    assert source.provenance["previous_raw_sha256"] != source.provenance["raw_sha256"]
    assert activity.provenance["last_reimport"]["raw_sha256"] == source.provenance["raw_sha256"]


def test_reimportacion_sin_cambios_no_regenera_filas_derivadas(db, fit_account):
    account, fit_dir = fit_account
    (fit_dir / "run.fit").write_bytes(build_fit(SyntheticActivity()))
    orchestrator = IngestionOrchestrator(db)
    orchestrator.run(account, GarminFitProvider())
    stream_id = db.query(ActivityStreamSet).one().id

    summary = orchestrator.run(account, GarminFitProvider())

    assert summary.reimported == 1
    assert db.query(ActivityStreamSet).one().id == stream_id
    assert db.query(RawFile).count() == 1


def test_backfill_quality_restaura_gap_summary_sin_duplicar(db, fit_account):
    account, fit_dir = fit_account
    (fit_dir / "run.fit").write_bytes(build_fit(SyntheticActivity()))
    IngestionOrchestrator(db).run(account, GarminFitProvider())
    stream_set = db.query(ActivityStreamSet).one()
    stream_set.gap_summary = {}
    db.flush()

    summary = backfill_stream_quality(db, account.athlete_id)

    assert summary.processed == 1
    assert summary.changed == 0
    assert stream_set.gap_summary["quality_version"] == "p2.1"
    assert db.query(ActivityStreamSet).count() == 1


def test_cambio_de_huso_horario_queda_marcado_sin_degradar(db, fit_account):
    account, fit_dir = fit_account
    first = SyntheticActivity(utc_offset_s=-3 * 3600)
    second = SyntheticActivity(
        start=first.start.replace(year=2024, month=3, day=11),
        utc_offset_s=-5 * 3600,
        serial_number=first.serial_number + 1,
    )
    (fit_dir / "1.fit").write_bytes(build_fit(first))
    (fit_dir / "2.fit").write_bytes(build_fit(second))

    summary = IngestionOrchestrator(db).run(account, GarminFitProvider())

    assert summary.created == 2
    activities = db.query(Activity).order_by(Activity.start_time_utc).all()
    assert activities[0].quality_flags == []
    assert activities[1].quality_flags == ["timezone_changed"]
    assert activities[1].data_quality == "authoritative"
