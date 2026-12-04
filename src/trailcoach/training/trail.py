"""MÃ©tricas especÃ­ficas de trail: subida/bajada por separado, VAM y carga excÃ©ntrica.

Funciones puras sobre streams ya normalizados. Nada se inventa: si no hay
altitud o distancia suficiente, las mÃ©tricas son None y la UI lo indica.
La carga excÃ©ntrica es una estimaciÃ³n heurÃ­stica y se etiqueta como tal.
"""

from __future__ import annotations

import numpy as np

GRADE_MIN_PCT = 5.0  # umbral habitual para separar subida/bajada de terreno llano
SMOOTH_M = 30.0  # ventana de suavizado vertical para no amplificar ruido GPS/barÃ³metro


def _grade_series(t: np.ndarray, alt: np.ndarray, dist: np.ndarray) -> np.ndarray:
    """Pendiente en % entre puntos separados ~SMOOTH_M, con NaN donde no hay base."""
    grade = np.full_like(t, np.nan, dtype=float)
    if len(t) < 3:
        return grade
    # ventana simple: Ã­ndice j tal que dist[i]-dist[j] >= SMOOTH_M
    j = 0
    for i in range(len(t)):
        while j < i and dist[i] - dist[j] >= SMOOTH_M:
            j += 1
        base = dist[i] - dist[j]
        if base >= SMOOTH_M * 0.5:
            grade[i] = (alt[i] - alt[j]) / base * 100.0
    return grade


def climb_split(
    t: np.ndarray, alt: np.ndarray, dist: np.ndarray
) -> dict[str, float | None]:
    """Separa tiempo/distancia/desnivel en subida (>5 %), bajada (<-5 %) y llano."""
    grade = _grade_series(t, alt, dist)
    dt = np.diff(t, prepend=t[0])
    dt[0] = dt[1] if len(dt) > 1 else 0.0
    valid = ~np.isnan(grade)
    out: dict[str, float | None] = {}
    for key, mask in (
        ("up", valid & (grade >= GRADE_MIN_PCT)),
        ("down", valid & (grade <= -GRADE_MIN_PCT)),
        ("flat", valid & (np.abs(grade) < GRADE_MIN_PCT)),
    ):
        if not mask.any():
            out[f"{key}_time_s"] = 0.0
            out[f"{key}_dist_m"] = 0.0
            continue
        idx = [int(x) for x in np.where(mask)[0]]
        out[f"{key}_time_s"] = float(dt[mask].sum())
        out[f"{key}_dist_m"] = float(
            sum(dist[min(i + 1, len(dist) - 1)] - dist[i] for i in idx)
        )
    up_mask = valid & (grade >= GRADE_MIN_PCT)
    down_mask = valid & (grade <= -GRADE_MIN_PCT)
    if up_mask.any():
        idx = [int(x) for x in np.where(up_mask)[0]]
        out["ascent_on_up_m"] = float(
            sum(max(alt[min(i + 1, len(alt) - 1)] - alt[i], 0.0) for i in idx)
        )
    else:
        out["ascent_on_up_m"] = 0.0
    if down_mask.any():
        idx = [int(x) for x in np.where(down_mask)[0]]
        out["descent_on_down_m"] = float(
            sum(max(alt[i] - alt[min(i + 1, len(alt) - 1)], 0.0) for i in idx)
        )
    else:
        out["descent_on_down_m"] = 0.0
    return out


def best_vam(t: np.ndarray, alt: np.ndarray, window_s: float = 300.0) -> float | None:
    """Mejor VAM (metros verticales/hora) sostenido al menos `window_s` segundos."""
    if len(t) < 2 or t[-1] - t[0] < window_s:
        return None
    best = None
    j = 0
    for i in range(len(t)):
        while t[i] - t[j] > window_s:
            j += 1
        span = t[i] - t[j]
        if span >= window_s * 0.95 and span > 0:
            gain = alt[i] - alt[j]
            if gain > 0:
                vam = gain / span * 3600.0
                if best is None or vam > best:
                    best = vam
    return round(best, 0) if best is not None else None


def eccentric_load_estimate(descent_m: float | None, duration_s: float | None) -> float | None:
    """EstimaciÃ³n heurÃ­stica de carga excÃ©ntrica de bajada (etiquetada como estimada).

    Ãndice simple: metros de descenso por hora de sesiÃ³n. No es una medida
    fisiolÃ³gica directa; sirve para comparar sesiones del mismo atleta.
    """
    if not descent_m or not duration_s or duration_s <= 0:
        return None
    return round(descent_m / (duration_s / 3600.0), 0)
