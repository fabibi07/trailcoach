"""Plan orientativo hacia una carrera objetivo (heurísticas simples, no prescripción)."""

from __future__ import annotations

import statistics
from datetime import date, timedelta
from typing import Any

LONG_RACE_KM = 30.0
RAMP_MAX_WEEKLY = 1.10  # progresión máxima del 10 % semanal


def km_effort(distance_km: float, ascent_m: float | None) -> float:
    """Km-esfuerzo: equivalencia habitual 100 m de D+ ≈ 1 km en llano (estimado)."""
    return distance_km + (ascent_m or 0.0) / 100.0


def effort_ratio(distance_km: float, ascent_m: float | None, duration_h: float) -> float | None:
    """Km-esfuerzo por hora de una actividad; None si la sesión es muy corta."""
    if duration_h < 1.0 or distance_km < 5.0:
        return None
    return km_effort(distance_km, ascent_m) / duration_h


def predict_time_h(
    distance_km: float,
    ascent_m: float | None,
    ratios: list[float],
) -> dict[str, Any] | None:
    """Predicción de tiempo con rango, desde el ritmo-esfuerzo real del atleta.

    Usa los km-esfuerzo/hora de sus propias actividades largas recientes:
    la mediana da el escenario central y los percentiles 25/75 el rango.
    Es una estimación etiquetada: no considera clima, técnica del terreno
    ni el día de forma, y asume terreno comparable al de los entrenos.
    """
    if len(ratios) < 3:
        return None
    rs = sorted(ratios)
    med = statistics.median(rs)
    q1 = statistics.quantiles(rs, n=4)[0]
    q3 = statistics.quantiles(rs, n=4)[2]
    effort = km_effort(distance_km, ascent_m)
    return {
        "low_h": round(effort / q3, 1),  # más rápido: ratio alto (p75)
        "mid_h": round(effort / med, 1),
        "high_h": round(effort / q1, 1),  # más lento: ratio bajo (p25)
        "samples": len(rs),
        "method": "km-esfuerzo/hora propios (mediana y percentiles 25/75)",
        "estimated": True,
    }


def taper_checklist(race_date: date, taper: int) -> list[dict[str, Any]]:
    """Checklist de taper con fechas concretas hacia atrás desde la carrera."""
    start = race_date - timedelta(days=taper)
    items = [
        (start, "Empieza el taper: baja el volumen 30-50 %, mantén algo de intensidad"),
        (race_date - timedelta(days=7), "Última semana: sesiones cortas, nada nuevo"),
        (race_date - timedelta(days=5), "Revisa y prepara material (mochila, bastones, capas)"),
        (race_date - timedelta(days=4), "Corta las tiradas largas; solo activaciones de 20-40 min"),
        (race_date - timedelta(days=3), "Aumenta hidratos de carbono; duerme 8 h+"),
        (race_date - timedelta(days=2), "Descanso o trote muy suave; revisa el track y el perfil"),
        (race_date - timedelta(days=1), "Descanso completo, material listo, cena familiar"),
    ]
    return [
        {"date": d.isoformat(), "label": label, "days_before": (race_date - d).days}
        for d, label in items
    ]


def weekly_targets(
    *,
    today: date,
    race_date: date,
    taper: int,
    current_km: float,
    current_ascent_m: float,
    target_km_week: float,
    target_ascent_week: float,
) -> list[dict[str, Any]]:
    """Progresión semanal de km y D+ hasta el taper (ramp ≤10 %, etiquetada como guía)."""
    rows: list[dict[str, Any]] = []
    week_start = today - timedelta(days=today.weekday())
    km = max(current_km, 1.0)
    asc = max(current_ascent_m, 1.0)
    while week_start < race_date:
        week_end = week_start + timedelta(days=6)
        days_to_race = (race_date - week_start).days
        if days_to_race <= taper:
            # semanas de taper: recorte progresivo 30-50 %
            frac = max(0.5, days_to_race / taper) if taper else 0.5
            km_target = round(target_km_week * 0.7 * frac, 1)
            asc_target = round(target_ascent_week * 0.7 * frac)
            label = "taper"
        else:
            km = min(km * RAMP_MAX_WEEKLY, target_km_week)
            asc = min(asc * RAMP_MAX_WEEKLY, target_ascent_week)
            km_target = round(km, 1)
            asc_target = round(asc)
            label = "build"
        rows.append(
            {
                "week_start": week_start.isoformat(),
                "week_end": min(week_end, race_date).isoformat(),
                "km_target": km_target,
                "ascent_target_m": asc_target,
                "phase": label,
                "is_race_week": days_to_race <= 6,
            }
        )
        week_start += timedelta(days=7)
        if len(rows) >= 20:  # límite de visualización
            break
    return rows


def taper_days(distance_km: float) -> int:
    return 14 if distance_km >= LONG_RACE_KM else 10


def phase(days_left: int, taper: int) -> tuple[str, str]:
    if days_left < 0:
        return "done", "La carrera ya pasó. Define una nueva carrera objetivo."
    if days_left <= 7:
        return "race_week", "Semana de carrera: sesiones cortas, algo de ritmo y mucho descanso."
    if days_left <= taper:
        return "taper", "Taper: baja el volumen un 30-50 % y mantén algo de intensidad."
    if days_left <= taper + 28:
        return "peak", "Bloque específico: tiradas largas y D+ parecidos a la carrera."
    return "build", "Construcción: sube volumen y D+ de forma gradual (≤10 % por semana)."


def build_plan(
    *,
    today: date,
    race_date: date,
    distance_km: float,
    ascent_m: float | None,
    target_time_h: float | None,
    ctl: float | None,
    tsb: float | None,
    weekly_avg_km: float,
    weekly_avg_ascent_m: float,
    longest_h_28d: float,
    longest_km_28d: float,
    effort_ratios: list[float] | None = None,
) -> dict[str, Any]:
    days_left = (race_date - today).days
    taper = taper_days(distance_km)
    ph, advice = phase(days_left, taper)
    # km-esfuerzo = km + D+/100, a ~7 km-esfuerzo/h si no hay tiempo objetivo
    est_h = target_time_h or (distance_km + (ascent_m or 0) / 100.0) / 7.0
    long_target_h = round(min(est_h * 0.65, 5.0), 1)
    ascent_week_target = round((ascent_m or 0) * (1.0 if distance_km <= 50 else 0.7))
    km_week_target = min(distance_km * 1.2, 100.0)
    checks = [
        {
            "label": "Tirada larga (últimas 4 semanas)",
            "current": round(longest_h_28d, 1),
            "target": long_target_h,
            "unit": "h",
            "ok": longest_h_28d >= long_target_h * 0.9,
        },
        {
            "label": "D+ semanal promedio",
            "current": round(weekly_avg_ascent_m),
            "target": ascent_week_target,
            "unit": "m",
            "ok": weekly_avg_ascent_m >= ascent_week_target * 0.8,
        },
        {
            "label": "Km semanales promedio",
            "current": round(weekly_avg_km, 1),
            "target": round(km_week_target, 1),
            "unit": "km",
            "ok": weekly_avg_km >= km_week_target * 0.8,
        },
    ]
    prediction = predict_time_h(distance_km, ascent_m, effort_ratios or [])
    targets = weekly_targets(
        today=today,
        race_date=race_date,
        taper=taper,
        current_km=weekly_avg_km,
        current_ascent_m=weekly_avg_ascent_m,
        target_km_week=km_week_target,
        target_ascent_week=float(ascent_week_target or 0),
    )
    return {
        "days_left": days_left,
        "weeks_left": round(days_left / 7, 1),
        "taper_start": (race_date - timedelta(days=taper)).isoformat(),
        "phase": ph,
        "advice": advice,
        "estimated_time_h": round(est_h, 1),
        "predicted_time": prediction,
        "taper_checklist": taper_checklist(race_date, taper) if days_left > 0 else [],
        "weekly_targets": targets,
        "ctl": ctl,
        "tsb": tsb,
        "race_day_tsb_target": [5, 25],
        "longest_km_28d": round(longest_km_28d, 1),
        "checks": checks,
    }
