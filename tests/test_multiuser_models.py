"""Modelos multiusuario: user, coach_athlete_access, sync_job, athlete.user_id."""

import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from trailcoach.db.models import Athlete, CoachAthleteAccess, SyncJob, User


def test_user_defaults_y_email_unico(db):
    user = User(email="entrenador@example.com", display_name="Entrenador")
    db.add(user)
    db.commit()
    assert user.role == "athlete"
    assert user.status == "invited"
    assert user.created_at is not None

    db.add(User(email="entrenador@example.com"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_atleta_vinculado_a_usuario(db):
    user = User(email="ale@example.com", google_sub="google-sub-123")
    db.add(user)
    db.flush()
    athlete = Athlete(display_name="Ale", sex="F", user_id=user.id)
    db.add(athlete)
    db.commit()
    assert athlete.user_id == user.id
    assert athlete.status == "active"
    assert athlete.onboarding_status == "complete"


def test_acceso_entrenador_unico_por_par(db):
    coach = User(email="coach@example.com", role="coach")
    athlete = Athlete(display_name="Pia", sex="F")
    db.add_all([coach, athlete])
    db.commit()

    db.add(CoachAthleteAccess(coach_user_id=coach.id, athlete_id=athlete.id))
    db.commit()

    db.add(CoachAthleteAccess(coach_user_id=coach.id, athlete_id=athlete.id))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_sync_job_ciclo_basico(db):
    athlete = Athlete(display_name="Esteban", sex="M")
    db.add(athlete)
    db.commit()

    job = SyncJob(athlete_id=athlete.id, kind="daily")
    db.add(job)
    db.commit()
    assert job.status == "pending"
    assert job.created_at is not None

    job.status = "succeeded"
    job.stats_json = {"activities_new": 2, "wellness_days": 1}
    db.commit()

    recargado = db.query(SyncJob).filter_by(athlete_id=athlete.id).one()
    assert recargado.status == "succeeded"
    assert recargado.stats_json["activities_new"] == 2


def test_atleta_sin_usuario_sigue_funcionando(db):
    """Los atletas migrados parten sin usuario vinculado (nullable)."""
    athlete = Athlete(display_name="Fabian", sex="M")
    db.add(athlete)
    db.commit()
    assert athlete.user_id is None
    assert uuid.UUID(str(athlete.id))
