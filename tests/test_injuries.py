"""Tests del registro de lesiones/molestias autoreportadas."""

from datetime import date, timedelta

from trailcoach.training.insights import injury_insight


def _inj(severity: int, days_ago: int = 3, zone: str = "rodilla") -> dict:
    return {
        "start_date": str(date.today() - timedelta(days=days_ago)),
        "zone": zone,
        "kind": "dolor",
        "severity": severity,
    }


def test_sin_lesiones_no_hay_insight():
    assert injury_insight([], date.today()) is None


def test_severidad_alta_es_alerta():
    ins = injury_insight([_inj(4)], date.today())
    assert ins is not None
    assert ins.level == "alert"
    assert "rodilla" in ins.title


def test_severidad_media_es_warn():
    ins = injury_insight([_inj(3)], date.today())
    assert ins is not None
    assert ins.level == "warn"


def test_severidad_leve_es_info():
    ins = injury_insight([_inj(1)], date.today())
    assert ins is not None
    assert ins.level == "info"


def test_la_mas_severa_define_el_nivel():
    ins = injury_insight([_inj(1, zone="tobillo"), _inj(5, zone="cadera")], date.today())
    assert ins is not None
    assert ins.level == "alert"
    assert "cadera" in ins.title
    assert "y 1 más" in ins.title
