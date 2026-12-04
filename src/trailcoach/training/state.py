"""Estado del atleta: ACWR, monotonía/strain de Foster y readiness diario.

Funciones puras: reciben series ya calculadas y devuelven valores con su
interpretación. Nada se inventa: si faltan datos, devuelven None y la UI lo
muestra como "sin datos".
"""

from __future__ import annotations

from statistics import mean, pstdev

# Rangos ACWR habituales en literatura (Gabbett): zona "segura" 0.8-1.3,
# riesgo alto >1.5. Son heurísticas, no diagnósticos.
ACWR_LOW = 0.8
ACWR_HIGH = 1.3
ACWR_DANGER = 1.5
STRAIN_ALERT = 5000.0  # referencia Foster para semanas muy monótonas y densas


def acwr(load_7d: float | None, load_28d: float | None) -> float | None:
    """Ratio agudo/crónico: carga de 7 días sobre el promedio semanal de 28 días."""
    if not load_28d or load_28d <= 0 or load_7d is None:
        return None
    chronic_weekly = load_28d / 4.0
    if chronic_weekly <= 0:
        return None
    return round(load_7d / chronic_weekly, 2)


def acwr_zone(value: float | None) -> str:
    if value is None:
        return "unknown"
    if value > ACWR_DANGER:
        return "danger"
    if value > ACWR_HIGH:
        return "high"
    if value < ACWR_LOW:
        return "low"
    return "sweet_spot"


def foster(daily_loads: list[float]) -> dict[str, float | None]:
    """Monotonía y strain de Foster sobre los días dados (incluye días en 0).

    monotony = media / desviación estándar; strain = carga total x monotonía.
    Requiere al menos 2 días con alguna variación; si todos los días son
    iguales no hay monotonía calculable.
    """
    if len(daily_loads) < 2:
        return {"monotony": None, "strain": None}
    avg = mean(daily_loads)
    sd = pstdev(daily_loads)
    if avg <= 0 or sd <= 0:
        return {"monotony": None, "strain": None}
    monotony = round(avg / sd, 2)
    strain = round(sum(daily_loads) * monotony, 0)
    return {"monotony": monotony, "strain": strain}


def readiness(
    hrv_ms: float | None,
    hrv_low: float | None,
    hrv_high: float | None,
    sleep_h: float | None,
    tsb: float | None,
) -> dict[str, object]:
    """Readiness 0-100 desde datos ya calculados: HRV (45%), sueño (30%), forma (25%).

    Cada componente es una proporción 0-1; si falta, su peso se reparte entre
    los presentes. No se inventan valores faltantes.
    """
    parts: list[tuple[float, float]] = []
    components: dict[str, dict[str, float | str | None]] = {}

    if hrv_ms is not None and hrv_low is not None and hrv_high is not None and hrv_high > hrv_low:
        if hrv_ms <= hrv_low:
            frac = 0.5 * max(hrv_ms / hrv_low, 0.0)
        elif hrv_ms >= hrv_high:
            frac = 1.0
        else:
            frac = 0.5 + 0.5 * (hrv_ms - hrv_low) / (hrv_high - hrv_low)
        frac = min(max(frac, 0.0), 1.0)
        parts.append((frac, 0.45))
        components["hrv"] = {
            "frac": round(frac, 2),
            "weight": 0.45,
            "detail": f"HRV {hrv_ms:.0f} ms vs. rango habitual {hrv_low:.0f}-{hrv_high:.0f} ms",
        }

    if sleep_h is not None:
        # 9 h o más = 1.0; 5 h o menos = 0.0; lineal entre medio.
        frac = min(max((sleep_h - 5.0) / 4.0, 0.0), 1.0)
        parts.append((frac, 0.30))
        components["sleep"] = {
            "frac": round(frac, 2),
            "weight": 0.30,
            "detail": f"sueño {sleep_h:.1f} h (5 h = 0 %, 9 h = 100 %)",
        }

    if tsb is not None:
        # TSB -30 o peor = 0; +20 o mejor = 1; lineal.
        frac = min(max((tsb + 30.0) / 50.0, 0.0), 1.0)
        parts.append((frac, 0.25))
        components["form"] = {
            "frac": round(frac, 2),
            "weight": 0.25,
            "detail": f"forma TSB {tsb:+.0f} (-30 = 0 %, +20 = 100 %)",
        }

    if not parts:
        return {"score": None, "label": "sin datos", "components": {}}
    total_w = sum(w for _, w in parts)
    score = round(100 * sum(f * w for f, w in parts) / total_w)
    if score >= 75:
        label = "listo"
    elif score >= 55:
        label = "moderado"
    elif score >= 35:
        label = "bajo"
    else:
        label = "descansar"
    return {"score": score, "label": label, "components": components}
