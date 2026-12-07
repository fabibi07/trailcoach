"""Resolución del atleta por request (contextvar + middleware).

En la BD central hay varios atletas. El middleware lee `?athlete_id=` de la
query string y lo deja en una contextvar; los endpoints lo resuelven con
`resolve_athlete` sin cambiar su firma. Sin parámetro, se usa el primer
atleta (compatibilidad con instancias de un solo atleta y con los tests).

OJO: esto es selección de contexto, NO autorización. La seguridad real
llega con el login (Fase B3); hasta entonces cualquier viewer puede cambiar
de atleta — aceptable solo en red de confianza.
"""

from __future__ import annotations

import contextvars
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from trailcoach.db.models import Athlete

athlete_id_ctx: contextvars.ContextVar[UUID | None] = contextvars.ContextVar(
    "trailcoach_athlete_id", default=None
)


def resolve_athlete(db: Session, athlete_id: UUID | None = None) -> Athlete:
    """Atleta del request: por id explícito, por contextvar, o el primero."""
    aid = athlete_id or athlete_id_ctx.get()
    if aid is not None:
        athlete = db.query(Athlete).filter(Athlete.id == aid).first()
        if athlete is None:
            raise HTTPException(404, "Atleta no encontrado")
        return athlete
    athlete = db.query(Athlete).order_by(Athlete.created_at).first()
    if athlete is None:
        raise HTTPException(404, "No athlete configured")
    return athlete
