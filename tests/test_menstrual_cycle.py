"""Estado del ciclo menstrual: proyeccion desde el snapshot del sync."""

from datetime import date

from trailcoach.api.main import menstrual_cycle_state
from trailcoach.db.models import Athlete, AthleteSourceAccount

SUMMARY = {
    "startDate": "2026-11-26",
    "dayInCycle": 11,
    "periodLength": 5,
    "currentPhase": 2,
    "lengthOfCurrentPhase": 23,
    "daysUntilNextPhase": 18,
    "fertileWindowStart": 29,
    "lengthOfFertileWindow": 7,
    "predictedCycleLength": 46,
    "cycleType": "REGULAR",
    "predictedCycle": False,
}


def _atleta_con_snapshot(db, fetched: date, summary=SUMMARY):
    athlete = Athlete(display_name="Test", sex="F")
    db.add(athlete)
    db.flush()
    account = AthleteSourceAccount(
        athlete_id=athlete.id,
        source="garmin_connect",
        cursor_json={
            "menstrual_cycle": {
                "fetched_at": fetched.isoformat(),
                "summary": summary,
            }
        },
    )
    db.add(account)
    db.commit()
    return athlete


def test_sin_snapshot_devuelve_none(db):
    athlete = Athlete(display_name="Test", sex="F")
    db.add(athlete)
    db.commit()
    assert menstrual_cycle_state(db, athlete, date(2026, 12, 6)) is None


def test_snapshot_del_dia_no_proyecta(db):
    hoy = date(2026, 12, 6)
    athlete = _atleta_con_snapshot(db, hoy)
    state = menstrual_cycle_state(db, athlete, hoy)
    assert state is not None
    assert state["phase"] == "folicular"
    assert state["day_in_cycle"] == 11
    assert state["days_until_next_phase"] == 18
    assert state["predicted_cycle_length_d"] == 46


def test_proyeccion_lineal_en_dias_sin_sync(db):
    hoy = date(2026, 12, 9)
    athlete = _atleta_con_snapshot(db, date(2026, 12, 6))
    state = menstrual_cycle_state(db, athlete, hoy)
    assert state["day_in_cycle"] == 14  # 11 + 3 dias sin sync
    assert state["days_until_next_phase"] == 15  # 18 - 3


def test_fases_mapeadas(db):
    hoy = date(2026, 12, 6)
    for fase, nombre in ((1, "menstrual"), (2, "folicular"), (3, "ovulatoria"), (4, "lutea")):
        summary = {**SUMMARY, "currentPhase": fase}
        athlete = _atleta_con_snapshot(db, hoy, summary)
        assert menstrual_cycle_state(db, athlete, hoy)["phase"] == nombre
        db.delete(db.query(AthleteSourceAccount).filter_by(athlete_id=athlete.id).first())
        db.delete(athlete)
        db.commit()


def test_days_until_no_negativo(db):
    hoy = date(2027, 1, 10)  # muchos dias sin sync
    athlete = _atleta_con_snapshot(db, date(2026, 12, 6))
    state = menstrual_cycle_state(db, athlete, hoy)
    assert state["days_until_next_phase"] == 0


def test_snapshot_malformado_no_rompe(db):
    athlete = Athlete(display_name="Test", sex="F")
    db.add(athlete)
    db.flush()
    db.add(
        AthleteSourceAccount(
            athlete_id=athlete.id,
            source="garmin_connect",
            cursor_json={"menstrual_cycle": {"fetched_at": "no-es-fecha", "summary": {}}},
        )
    )
    db.commit()
    assert menstrual_cycle_state(db, athlete, date(2026, 12, 6)) is None
