"""Tests de resolucion de atleta multiusuario (B4-lite): contextvar y fallback."""

import pytest
from fastapi import HTTPException

from trailcoach.api.context import athlete_id_ctx, resolve_athlete
from trailcoach.db.models import Athlete


def _mk_athlete(db, nombre: str) -> Athlete:
    a = Athlete(display_name=nombre)
    db.add(a)
    db.commit()
    return a


def test_resolve_por_id_explicito(db):
    a1 = _mk_athlete(db, "Atleta Uno")
    a2 = _mk_athlete(db, "Atleta Dos")
    assert resolve_athlete(db, a2.id).id == a2.id
    assert resolve_athlete(db, a1.id).id == a1.id


def test_resolve_fallback_primer_atleta(db):
    a1 = _mk_athlete(db, "Primero")
    _mk_athlete(db, "Segundo")
    # sin parametro ni contextvar -> el primero creado (comportamiento legacy)
    assert resolve_athlete(db).id == a1.id


def test_resolve_contextvar_tiene_preferencia(db):
    a1 = _mk_athlete(db, "Primero")
    a2 = _mk_athlete(db, "Segundo")
    token = athlete_id_ctx.set(a2.id)
    try:
        assert resolve_athlete(db).id == a2.id
    finally:
        athlete_id_ctx.reset(token)
    # tras reset, vuelve el fallback
    assert resolve_athlete(db).id == a1.id


def test_resolve_id_inexistente_404(db):
    import uuid

    _mk_athlete(db, "Unico")
    with pytest.raises(HTTPException) as exc:
        resolve_athlete(db, uuid.uuid4())
    assert exc.value.status_code == 404


def test_resolve_sin_atletas_404(db):
    with pytest.raises(HTTPException) as exc:
        resolve_athlete(db)
    assert exc.value.status_code == 404
