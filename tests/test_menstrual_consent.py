"""Consentimiento menstrual: modelo y persistencia."""

from datetime import datetime, timezone

from trailcoach.db.models import Athlete


def test_consentimiento_por_defecto_nulo(db):
    athlete = Athlete(display_name="Test", sex="F")
    db.add(athlete)
    db.commit()
    assert athlete.menstrual_tracking_consent is None


def test_otorgar_y_revocar(db):
    athlete = Athlete(display_name="Test", sex="F")
    db.add(athlete)
    db.commit()

    athlete.menstrual_tracking_consent = "granted"
    athlete.menstrual_consent_updated_at = datetime.now(timezone.utc)
    db.commit()
    recargada = db.query(Athlete).filter_by(id=athlete.id).one()
    assert recargada.menstrual_tracking_consent == "granted"
    assert recargada.menstrual_consent_updated_at is not None

    recargada.menstrual_tracking_consent = "revoked"
    db.commit()
    assert db.query(Athlete).filter_by(id=athlete.id).one().menstrual_tracking_consent == "revoked"
