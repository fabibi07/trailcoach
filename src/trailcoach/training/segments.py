"""Segmentos de subida repetidos: extracción y comparación de rendimiento.

Los streams normalizados no guardan lat/lon hoy, así que la coincidencia
entre actividades se hace por firma de perfil (distancia, desnivel y
pendiente media con tolerancia estricta). Es una coincidencia heurística:
se etiqueta como estimada en la API y la UI. Dentro de una misma actividad
(repeticiones de cuesta o vueltas al mismo circuito) la confianza es alta.
"""

from __future__ import annotations

import numpy as np

from trailcoach.training.trail import GRADE_MIN_PCT, _grade_series

MIN_SEGMENT_M = 150.0  # largo mínimo para que una subida cuente como segmento
MIN_GAIN_M = 20.0  # desnivel mínimo; filtra lomas menores y ruido
MAX_DIP_S = 20.0  # pausa breve permitida sin cortar el segmento (cruce, falso llano)

# tolerancias de la firma de perfil para emparejar entre actividades
DIST_TOL = 0.08
GAIN_TOL = 0.08
GRADE_TOL_PCT = 1.5  # puntos porcentuales


def extract_climbs(
    t: np.ndarray, alt: np.ndarray, dist: np.ndarray, hr: np.ndarray | None = None
) -> list[dict[str, float | None]]:
    """Extrae subidas sostenidas como segmentos con tiempo, VAM y pulso medio."""
    grade = _grade_series(t, alt, dist)
    n = len(t)
    if n < 3:
        return []

    up = (~np.isnan(grade)) & (grade >= GRADE_MIN_PCT)
    segments: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if not up[i]:
            i += 1
            continue
        start = i
        last_up = i
        i += 1
        while i < n:
            if up[i]:
                last_up = i
                i += 1
                continue
            # tolerar baches cortos de terreno no-subida dentro de la subida
            j = i
            while j < n and not up[j] and t[j] - t[last_up] <= MAX_DIP_S:
                j += 1
            if j < n and up[j] and t[j] - t[last_up] <= MAX_DIP_S:
                i = j
                continue
            break
        segments.append((start, last_up))

    out: list[dict[str, float | None]] = []
    for start, end in segments:
        length = dist[end] - dist[start]
        gain = alt[end] - alt[start]
        dur = t[end] - t[start]
        if length < MIN_SEGMENT_M or gain < MIN_GAIN_M or dur <= 0:
            continue
        seg: dict[str, float | None] = {
            "start_s": float(t[start]),
            "end_s": float(t[end]),
            "duration_s": float(dur),
            "distance_m": round(float(length), 1),
            "gain_m": round(float(gain), 1),
            "mean_grade_pct": round(float(gain / length * 100.0), 1),
            "vam_mh": round(float(gain / dur * 3600.0), 0),
            "mean_hr_bpm": None,
        }
        if hr is not None and len(hr) == n:
            vals = hr[start : end + 1]
            vals = vals[~np.isnan(vals)]
            if len(vals) > 0:
                seg["mean_hr_bpm"] = round(float(vals.mean()), 0)
        out.append(seg)
    return out


def _same_climb(a: dict[str, float | None], b: dict[str, float | None]) -> bool:
    """Firma de perfil: distancia, desnivel y pendiente deben casi coincidir."""
    keys = ("distance_m", "gain_m", "mean_grade_pct")
    vals = [a[k] for k in keys] + [b[k] for k in keys]
    if not all(isinstance(x, (int, float)) and x for x in vals):
        return False
    fvals = [float(x) for x in vals]  # type: ignore[arg-type]
    da, ga, pa, db, gb, pb = fvals[0], fvals[1], fvals[2], fvals[3], fvals[4], fvals[5]
    return (
        abs(da - db) <= DIST_TOL * max(da, db)
        and abs(ga - gb) <= GAIN_TOL * max(ga, gb)
        and abs(pa - pb) <= GRADE_TOL_PCT
    )


def find_repeats_in_activity(climbs: list[dict[str, float | None]]) -> list[list[int]]:
    """Grupos de índices de subidas repetidas dentro de la misma actividad.

    Dos subidas largas casi idénticas en una misma sesión casi siempre son
    la misma cuesta repetida (entrenamiento de repeticiones o vueltas).
    """
    used: set[int] = set()
    groups: list[list[int]] = []
    for i, climb in enumerate(climbs):
        if i in used:
            continue
        group = [i]
        for j in range(i + 1, len(climbs)):
            if j not in used and _same_climb(climb, climbs[j]):
                group.append(j)
        if len(group) >= 2:
            groups.append(group)
            used.update(group)
    return groups


def match_across_activities(
    climbs_by_activity: dict[str, list[dict[str, float | None]]],
) -> list[dict[str, object]]:
    """Empareja subidas entre actividades por firma de perfil.

    Devuelve una entrada por subida repetida en 2+ actividades, con la mejor
    marca y la progresión temporal. Coincidencia heurística sin GPS:
    la etiqueta `estimated` va siempre en True.
    """
    clusters: list[list[tuple[str, dict[str, float | None]]]] = []
    for activity_id, climbs in climbs_by_activity.items():
        for climb in climbs:
            placed = False
            for cluster in clusters:
                # una sola subida por actividad en cada grupo: la primera que calce
                if _same_climb(cluster[0][1], climb) and all(
                    aid != activity_id for aid, _ in cluster
                ):
                    cluster.append((activity_id, climb))
                    placed = True
                    break
            if not placed:
                clusters.append([(activity_id, climb)])

    out: list[dict[str, object]] = []
    for cluster in clusters:
        if len(cluster) < 2:
            continue
        base = cluster[0][1]
        entries = [
            {
                "activity_id": aid,
                "duration_s": c["duration_s"],
                "vam_mh": c["vam_mh"],
                "mean_hr_bpm": c["mean_hr_bpm"],
            }
            for aid, c in cluster
        ]
        best_time = min(float(e["duration_s"]) for e in entries if e["duration_s"])
        out.append(
            {
                "estimated": True,
                "distance_m": base["distance_m"],
                "gain_m": base["gain_m"],
                "mean_grade_pct": base["mean_grade_pct"],
                "times_repeated": len(cluster),
                "best_time_s": best_time,
                "entries": entries,
            }
        )
    return out
