"""Estimación de umbrales del atleta a partir de sus datos (funciones puras).

No accede a la base de datos ni conoce fuentes concretas: recibe evidencia por
actividad (streams y ajustes `device_*` neutrales), FC de reposo diaria y
devuelve candidatos mensuales y la selección efectiva (D1–D7 de P0.3).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import median
from typing import Any, cast

import numpy as np

HR_MIN_VALID = 30.0
HR_MAX_VALID = 220.0
HR_MAX_JUMP_BPM_S = 8.0
MAX_GAP_S = 10.0

HR_MAX_WINDOW_S = 30.0
LTHR_WINDOW_S = 1200.0
LTHR_FROM_20MIN = 0.95
PACE_HR_TOLERANCE = 3.0
PACE_MIN_SEGMENT_S = 480.0
PACE_MIN_SEGMENTS = 3

HR_MAX_LOOKBACK_DAYS = 365
HR_MAX_MIN_ACTIVITIES = 10
LTHR_LOOKBACK_DAYS = 90
PACE_LOOKBACK_DAYS = 90
RESTING_MIN_DAYS = 7
LTHR_WARN_DIFF_BPM = 5.0

SPEED_MAX_VALID = 7.0
ACCEL_MAX_MPS2 = 3.0
POWER_MAX_VALID = 1500.0
FTP_FROM_20MIN = 0.95
MIN_20MIN_ACTIVITIES = 3
TEST_MIN_LTHR_RATIO = 0.90
STRONG_TEST_MIN_LTHR_RATIO = 0.95
MIN_MOVING_SPEED_MPS = 1.0
MIN_MOVING_FRACTION = 0.95
EFFORT_REFERENCE_QUANTILE = 0.90
EFFORT_CONTINUITY_RATIO = 0.75
MAX_EFFORT_BREAK_S = 30.0
MIN_EFFORT_FRACTION = 0.85
TEST_LAP_TOLERANCE_RATIO = 0.08
TEST_LAP_MIN_OVERLAP = 0.80

RUN_SPORTS = {"running", "trail_running"}
INDOOR_SUB_SPORTS = {"treadmill", "indoor_running", "virtual_activity"}
NON_ROAD_SUB_SPORTS = {"treadmill", "indoor_running", "virtual_activity", "trail"}

DEVICE_METRICS = {
    "hr_max_bpm": "device_hr_max_bpm",
    "lthr_bpm": "device_lthr_bpm",
    "resting_hr_bpm": "device_resting_hr_bpm",
    "ftp_power_w": "device_ftp_power_w",
}
UNITS = {
    "hr_max_bpm": "bpm",
    "lthr_bpm": "bpm",
    "resting_hr_bpm": "bpm",
    "ftp_power_w": "W",
    "ftp_pace_mps": "m/s",
}
# D1: orden de preferencia entre candidatos automáticos (los manuales siempre ganan).
# Cada entrada es un `method` o un `source`. LTHR prefiere el dispositivo (D3);
# FTP de potencia prefiere el derivado (E4); ritmo prefiere tramos a LTHR (D5, E1).
# `device_settings` (zonas actuales vía API) va último: es la configuración vigente
# aplicada retrospectivamente y solo se usa donde no hay evidencia del período.
PREFERENCE = {
    "hr_max_bpm": ["derived", "device", "device_settings"],
    "lthr_bpm": ["device", "derived", "device_settings"],
    "resting_hr_bpm": ["derived", "device"],
    "ftp_power_w": ["power_20min_x0.95_90d", "device"],
    "ftp_pace_mps": [
        "lthr_segments_90d",
        "gap_20min_continuous_x0.95_90d",
        "gap_20min_x0.95_90d",
    ],
}
# D7: cambio mínimo para versionar (absoluto en ppm, relativo en el resto).
MIN_CHANGE_ABS = {"hr_max_bpm": 2.0, "lthr_bpm": 2.0, "resting_hr_bpm": 2.0}
MIN_CHANGE_REL = 0.02


@dataclass
class ActivityEvidence:
    """Resumen de una actividad para estimar umbrales."""

    day: date
    sport: str
    sub_sport: str | None = None
    max_hr_30s: float | None = None
    best_hr_20min: float | None = None
    best_gap_20min: float | None = None
    best_power_20min: float | None = None
    best_gap_20min_evidence: dict[str, Any] = field(default_factory=dict)
    device: dict[str, float] = field(default_factory=dict)
    t_s: np.ndarray | None = None
    hr_bpm: np.ndarray | None = None
    speed_mps: np.ndarray | None = None

    @property
    def is_run(self) -> bool:
        return self.sport in RUN_SPORTS

    @property
    def is_outdoor_run(self) -> bool:
        return self.is_run and (self.sub_sport or "") not in INDOOR_SUB_SPORTS

    @property
    def is_road_run(self) -> bool:
        return self.sport == "running" and (self.sub_sport or "") not in NON_ROAD_SUB_SPORTS


@dataclass(frozen=True)
class EffortWindow:
    """Ventana continua de esfuerzo usada como evidencia de un posible test."""

    mean: float
    start_s: float
    end_s: float
    continuous_s: float
    moving_fraction: float
    effort_fraction: float
    test_detection: str
    mean_hr_bpm: float | None = None
    mean_hr_final_bpm: float | None = None

    def as_evidence(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "start_s": round(self.start_s, 3),
            "end_s": round(self.end_s, 3),
            "continuous_effort_s": round(self.continuous_s, 1),
            "moving_fraction": round(self.moving_fraction, 3),
            "effort_fraction": round(self.effort_fraction, 3),
            "test_detection": self.test_detection,
        }
        if self.mean_hr_bpm is not None:
            out["mean_hr_bpm"] = round(self.mean_hr_bpm, 1)
        if self.mean_hr_final_bpm is not None:
            out["mean_hr_final_bpm"] = round(self.mean_hr_final_bpm, 1)
        return out


@dataclass
class Candidate:
    kind: str
    valid_from: date
    value: float
    unit: str
    method: str
    source: str
    confidence: float
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class EstimationResult:
    candidates: list[Candidate] = field(default_factory=list)
    effective: list[Candidate] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Streams
# ---------------------------------------------------------------------------
def guard_hr(t_s: np.ndarray, hr: np.ndarray) -> np.ndarray:
    """D6: máscara de muestras de pulso plausibles (no modifica el stream)."""
    ok: np.ndarray = np.isfinite(hr) & (hr >= HR_MIN_VALID) & (hr <= HR_MAX_VALID)
    if len(hr) > 1:
        dt = np.diff(t_s)
        rate = np.abs(np.diff(hr)) / np.where(dt > 0, dt, np.inf)
        ok[1:] &= rate <= HR_MAX_JUMP_BPM_S
    return ok


def best_mean(t_s: np.ndarray, values: np.ndarray, window_s: float) -> float | None:
    """Mayor media ponderada por tiempo en una ventana continua de `window_s`.

    Las ventanas con huecos mayores a `MAX_GAP_S` se descartan.
    """
    if len(t_s) < 2:
        return None
    dt = np.diff(t_s)
    seg = np.minimum(dt, MAX_GAP_S)
    area = np.concatenate([[0.0], np.cumsum(values[:-1] * seg)])
    covered = np.concatenate([[0.0], np.cumsum(seg)])
    gaps = np.concatenate([[0], np.cumsum(dt > MAX_GAP_S)])
    ends = np.searchsorted(t_s, t_s + window_s, side="left")
    best: float | None = None
    for i, j in enumerate(ends):
        if j >= len(t_s):
            break
        if gaps[j] != gaps[i]:
            continue
        span = covered[j] - covered[i]
        if span <= 0:
            continue
        mean = (area[j] - area[i]) / span
        if best is None or mean > best:
            best = float(mean)
    return best


def guard_speed(t_s: np.ndarray, speed: np.ndarray) -> np.ndarray:
    """E2: máscara de velocidades plausibles (descarta picos de GPS)."""
    ok: np.ndarray = np.isfinite(speed) & (speed >= 0) & (speed <= SPEED_MAX_VALID)
    if len(speed) > 1:
        dt = np.diff(t_s)
        accel = np.abs(np.diff(speed)) / np.where(dt > 0, dt, np.inf)
        ok[1:] &= accel <= ACCEL_MAX_MPS2
    return ok


def _bridge_short_breaks(t_s: np.ndarray, mask: np.ndarray, max_break_s: float) -> np.ndarray:
    bridged = mask.copy()
    i = 0
    while i < len(mask):
        if mask[i]:
            i += 1
            continue
        start = i
        while i < len(mask) and not mask[i]:
            i += 1
        end = i
        if start > 0 and end < len(mask):
            duration = float(t_s[end - 1] - t_s[start]) if end > start else 0.0
            if duration <= max_break_s:
                bridged[start:end] = True
    return cast(np.ndarray, bridged)


def _mask_segments(t_s: np.ndarray, mask: np.ndarray) -> list[tuple[int, int]]:
    segments: list[tuple[int, int]] = []
    start: int | None = None
    for i in range(len(t_s) + 1):
        inside = i < len(t_s) and mask[i] and (start is None or t_s[i] - t_s[i - 1] <= MAX_GAP_S)
        if inside and start is None:
            start = i
        elif not inside and start is not None:
            segments.append((start, i - 1))
            start = i if i < len(t_s) and mask[i] else None
    return segments


def _time_weighted_mean(times: np.ndarray, values: np.ndarray) -> float | None:
    finite = np.isfinite(values)
    if not finite.any():
        return None
    total = 0.0
    weight = 0.0
    for i in range(len(times) - 1):
        if not finite[i]:
            continue
        dt = float(times[i + 1] - times[i])
        if dt <= 0:
            continue
        dt = min(dt, MAX_GAP_S)
        total += float(values[i]) * dt
        weight += dt
    if weight > 0:
        return total / weight
    return float(np.mean(values[finite]))


def continuous_test_kind(continuous_s: float) -> str:
    if continuous_s >= 1800:
        return "continuous_30min"
    return "continuous_20min"


def best_effort_window(
    t_s: np.ndarray,
    moving_values: np.ndarray,
    effort_values: np.ndarray,
    window_s: float,
    hr_bpm: np.ndarray | None = None,
) -> EffortWindow | None:
    """Mejor ventana continua, descartando pausas y recuperaciones de intervalos."""
    if len(t_s) < 2 or not (len(t_s) == len(moving_values) == len(effort_values)):
        return None
    reference = float(np.quantile(effort_values, EFFORT_REFERENCE_QUANTILE))
    if not np.isfinite(reference) or reference <= 0:
        return None
    effort_floor = max(MIN_MOVING_SPEED_MPS, EFFORT_CONTINUITY_RATIO * reference)
    raw_effort = np.isfinite(effort_values) & (effort_values >= effort_floor)
    effort_mask = _bridge_short_breaks(t_s, raw_effort, MAX_EFFORT_BREAK_S)
    moving_mask = np.isfinite(moving_values) & (moving_values >= MIN_MOVING_SPEED_MPS)

    best: EffortWindow | None = None
    for seg_start, seg_end in _mask_segments(t_s, effort_mask):
        continuous_s = float(t_s[seg_end] - t_s[seg_start])
        if continuous_s < window_s:
            continue
        tt = t_s[seg_start : seg_end + 1]
        values = effort_values[seg_start : seg_end + 1]
        moving = moving_mask[seg_start : seg_end + 1].astype(float)
        effort = raw_effort[seg_start : seg_end + 1].astype(float)
        hr_segment = hr_bpm[seg_start : seg_end + 1] if hr_bpm is not None else None

        dt = np.diff(tt)
        weights = np.minimum(dt, MAX_GAP_S)
        area = np.concatenate([[0.0], np.cumsum(values[:-1] * weights)])
        covered = np.concatenate([[0.0], np.cumsum(weights)])
        moving_area = np.concatenate([[0.0], np.cumsum(moving[:-1] * weights)])
        effort_area = np.concatenate([[0.0], np.cumsum(effort[:-1] * weights)])
        ends = np.searchsorted(tt, tt + window_s, side="left")
        for i, j in enumerate(ends):
            if j >= len(tt):
                break
            span = covered[j] - covered[i]
            if span <= 0:
                continue
            mean = float((area[j] - area[i]) / span)
            moving_fraction = float((moving_area[j] - moving_area[i]) / span)
            effort_fraction = float((effort_area[j] - effort_area[i]) / span)
            if moving_fraction < MIN_MOVING_FRACTION or effort_fraction < MIN_EFFORT_FRACTION:
                continue
            if best is not None and mean <= best.mean:
                continue
            mean_hr = None
            mean_hr_final = None
            if hr_segment is not None:
                hr_times = tt[i : j + 1]
                hr_values = hr_segment[i : j + 1]
                mean_hr = _time_weighted_mean(hr_times, hr_values)
                final_start = float(hr_times[-1] - window_s / 2)
                final_mask = hr_times >= final_start
                mean_hr_final = _time_weighted_mean(hr_times[final_mask], hr_values[final_mask])
            best = EffortWindow(
                mean=mean,
                start_s=float(tt[i]),
                end_s=float(tt[j]),
                continuous_s=continuous_s,
                moving_fraction=moving_fraction,
                effort_fraction=effort_fraction,
                test_detection=continuous_test_kind(continuous_s),
                mean_hr_bpm=mean_hr,
                mean_hr_final_bpm=mean_hr_final,
            )
    return best


def best_gap_20min_detail(
    t_s: np.ndarray,
    speed: np.ndarray,
    gap: np.ndarray,
    hr_bpm: np.ndarray | None = None,
) -> EffortWindow | None:
    """Mejor ventana de 20 min de GAP con evidencia de continuidad e intensidad."""
    ok = guard_speed(t_s, speed) & np.isfinite(gap)
    hr_values = hr_bpm[ok] if hr_bpm is not None and len(hr_bpm) == len(t_s) else None
    return best_effort_window(t_s[ok], speed[ok], gap[ok], LTHR_WINDOW_S, hr_values)


def best_gap_20min(t_s: np.ndarray, speed: np.ndarray, gap: np.ndarray) -> float | None:
    """Mejor media de 20 min del ritmo ajustado por pendiente, con guarda E2."""
    detail = best_gap_20min_detail(t_s, speed, gap)
    return detail.mean if detail is not None else None


def detect_lap_test(
    window_start_s: float, window_end_s: float, laps: Iterable[tuple[float, float]]
) -> str | None:
    """Confirma si una ventana coincide con una vuelta de test de 20 o 30 min."""
    window_s = window_end_s - window_start_s
    if window_s <= 0:
        return None
    for lap_start, lap_end in laps:
        lap_s = lap_end - lap_start
        overlap = min(window_end_s, lap_end) - max(window_start_s, lap_start)
        if overlap < TEST_LAP_MIN_OVERLAP * window_s:
            continue
        for target_s, label in ((1200.0, "device_lap_20min"), (1800.0, "device_lap_30min")):
            if abs(lap_s - target_s) <= target_s * TEST_LAP_TOLERANCE_RATIO:
                return label
    return None


def best_power_20min(t_s: np.ndarray, power: np.ndarray) -> float | None:
    """Mejor media de 20 min de potencia (muestras fuera de rango descartadas)."""
    ok = np.isfinite(power) & (power >= 0) & (power <= POWER_MAX_VALID)
    return best_mean(t_s[ok], power[ok], LTHR_WINDOW_S)


def hr_summary(t_s: np.ndarray, hr: np.ndarray) -> tuple[float | None, float | None]:
    """(máx de 30 s, mejor media de 20 min) sobre el pulso con guarda D6."""
    ok = guard_hr(t_s, hr)
    t, h = t_s[ok], hr[ok]
    return best_mean(t, h, HR_MAX_WINDOW_S), best_mean(t, h, LTHR_WINDOW_S)


def threshold_pace_segments(
    t_s: np.ndarray, hr: np.ndarray, speed: np.ndarray, lthr: float
) -> list[float]:
    """Velocidad media de tramos continuos ≥ 8 min con FC en LTHR ± 3 (D5)."""
    ok = (
        guard_hr(t_s, hr)
        & guard_speed(t_s, speed)
        & (np.abs(hr - lthr) <= PACE_HR_TOLERANCE)
    )
    speeds: list[float] = []
    start: int | None = None
    for i in range(len(t_s) + 1):
        inside = i < len(t_s) and ok[i] and (start is None or t_s[i] - t_s[i - 1] <= MAX_GAP_S)
        if inside and start is None:
            start = i
        elif not inside and start is not None:
            end = i - 1
            if t_s[end] - t_s[start] >= PACE_MIN_SEGMENT_S:
                dt = np.diff(t_s[start : end + 1])
                total = float(np.sum(dt))
                mean_speed = float(np.sum(speed[start:end] * dt) / total)
                effort_time = float(
                    np.sum(dt[speed[start:end] >= EFFORT_CONTINUITY_RATIO * mean_speed])
                )
                if total > 0 and effort_time / total >= MIN_EFFORT_FRACTION:
                    speeds.append(mean_speed)
            start = i if i < len(t_s) and ok[i] else None
    return speeds


# ---------------------------------------------------------------------------
# Candidatos mensuales
# ---------------------------------------------------------------------------
def month_start(d: date) -> date:
    return d.replace(day=1)


def next_month(d: date) -> date:
    return (d.replace(day=28) + timedelta(days=4)).replace(day=1)


def months_between(first: date, last: date) -> list[date]:
    out, m = [], month_start(first)
    while m <= last:
        out.append(m)
        m = next_month(m)
    return out


def _window(evidence: Sequence[ActivityEvidence], end: date, days: int) -> list[ActivityEvidence]:
    start = end - timedelta(days=days)
    return [e for e in evidence if start < e.day <= end]


def _device_candidates(month: date, acts: list[ActivityEvidence]) -> list[Candidate]:
    out = []
    for kind, metric in DEVICE_METRICS.items():
        values = [e.device[metric] for e in acts if e.device.get(metric, 0) > 0]
        if values:
            out.append(
                Candidate(
                    kind,
                    month,
                    float(median(values)),
                    UNITS[kind],
                    "device_setting",
                    "device",
                    0.7,
                    {"metric": metric, "n_activities": len(values)},
                )
            )
    return out


def zones_seed_values(zones_payload: list[dict[str, Any]]) -> dict[str, float]:
    """Extrae valores semilla de umbrales desde zonas FC del dispositivo (API).

    El payload es la lista de `/biometric-service/heartRateZones/v2`. Se
    prefiere la configuración de RUNNING (la app es de carrera/trail) con
    respaldo en DEFAULT. Devuelve claves `lthr_bpm` / `hr_max_bpm` cuando
    tienen valores válidos.
    """
    if not zones_payload:
        return {}
    by_sport = {str(z.get("sport") or "").upper(): z for z in zones_payload}
    chosen: dict[str, Any] | None = None
    for sport in ("RUNNING", "DEFAULT"):
        if sport in by_sport:
            chosen = by_sport[sport]
            break
    if chosen is None:
        chosen = zones_payload[0]
    out: dict[str, float] = {}
    lthr = chosen.get("lactateThresholdHeartRateUsed")
    hr_max = chosen.get("maxHeartRateUsed")
    if lthr and HR_MIN_VALID < float(lthr) <= HR_MAX_VALID:
        out["lthr_bpm"] = float(lthr)
    if hr_max and HR_MIN_VALID < float(hr_max) <= HR_MAX_VALID:
        out["hr_max_bpm"] = float(hr_max)
    return out


def estimate(
    evidence: Iterable[ActivityEvidence],
    resting_hr_by_day: dict[date, float],
    device_zone_values: dict[str, float] | None = None,
) -> EstimationResult:
    """Candidatos mensuales y selección efectiva versionada (D1–D7).

    `device_zone_values` son los umbrales vigentes en el dispositivo (zonas
    FC vía API). Se usan solo como respaldo en meses sin ninguna otra
    evidencia del período: la configuración actual aplicada retrospectivamente
    es mejor aproximación que no tener umbral alguno.
    """
    acts = sorted(evidence, key=lambda e: e.day)
    days = [e.day for e in acts] + list(resting_hr_by_day)
    result = EstimationResult()
    if not days:
        return result
    monthly_lthr: dict[date, float] = {}
    for month in months_between(min(days), max(days)):
        end = next_month(month) - timedelta(days=1)
        in_month = [e for e in acts if month <= e.day <= end]
        cands = _device_candidates(month, in_month)

        runs = [e for e in _window(acts, end, HR_MAX_LOOKBACK_DAYS) if e.is_run and e.max_hr_30s]
        # Con poco historial el máximo observado subestima la FC máx: se usa el dispositivo.
        if len(runs) >= HR_MAX_MIN_ACTIVITIES:
            best = max(runs, key=lambda e: e.max_hr_30s or 0)
            cands.append(
                Candidate(
                    "hr_max_bpm",
                    month,
                    round(float(best.max_hr_30s or 0), 1),
                    "bpm",
                    "max_30s_365d",
                    "derived",
                    0.8,
                    {"n_activities": len(runs), "best_day": best.day.isoformat()},
                )
            )
        runs20 = [e for e in _window(acts, end, LTHR_LOOKBACK_DAYS) if e.is_run and e.best_hr_20min]
        if runs20:
            best20 = max(e.best_hr_20min or 0 for e in runs20)
            cands.append(
                Candidate(
                    "lthr_bpm",
                    month,
                    round(best20 * LTHR_FROM_20MIN, 1),
                    "bpm",
                    "best_20min_x0.95_90d",
                    "derived",
                    0.5,
                    {"n_activities": len(runs20), "best_20min_bpm": round(best20, 1)},
                )
            )
        rest = [v for d, v in resting_hr_by_day.items() if month <= d <= end]
        if len(rest) >= RESTING_MIN_DAYS:
            cands.append(
                Candidate(
                    "resting_hr_bpm",
                    month,
                    float(median(rest)),
                    "bpm",
                    "wellness_median_month",
                    "derived",
                    0.8,
                    {"n_days": len(rest), "min_bpm": min(rest)},
                )
            )

        if device_zone_values:
            for kind in ("lthr_bpm", "hr_max_bpm"):
                if device_zone_values.get(kind) and not any(c.kind == kind for c in cands):
                    cands.append(
                        Candidate(
                            kind,
                            month,
                            device_zone_values[kind],
                            "bpm",
                            "device_settings_api",
                            "device_settings",
                            0.4,
                            {
                                "note": "configuracion vigente del dispositivo, "
                                "sin evidencia del periodo"
                            },
                        )
                    )

        lthr_pick = _pick([c for c in cands if c.kind == "lthr_bpm"], "lthr_bpm")
        if lthr_pick is not None:
            monthly_lthr[month] = lthr_pick.value
        lthr = monthly_lthr.get(month) or _last(monthly_lthr)

        outdoor = _window(acts, end, PACE_LOOKBACK_DAYS)
        cands += _best20_candidates(
            month,
            outdoor,
            reference_lthr=lthr,
            require_test_validation=True,
        )

        device = next((c for c in cands if c.kind == "lthr_bpm" and c.source == "device"), None)
        derived = next((c for c in cands if c.kind == "lthr_bpm" and c.source == "derived"), None)
        if device and derived and abs(device.value - derived.value) > LTHR_WARN_DIFF_BPM:
            result.warnings.append(
                f"{month:%Y-%m}: LTHR dispositivo {device.value:.0f} vs derivado "
                f"{derived.value:.0f} (> {LTHR_WARN_DIFF_BPM:.0f} ppm)"
            )
        if lthr is not None:
            pace = _pace_candidate(month, _window(acts, end, PACE_LOOKBACK_DAYS), lthr)
            if pace is not None:
                cands.append(pace)
        result.candidates.extend(cands)
    result.effective = select_effective(result.candidates)
    return result


def is_strong_test_evidence(
    detail: dict[str, Any], reference_lthr: float | None
) -> bool:
    """Indica si una ventana es evidencia directa suficiente de un test."""
    if reference_lthr is None:
        return False
    mean_hr = detail.get("mean_hr_final_bpm") or detail.get("mean_hr_bpm")
    detection = str(detail.get("test_detection") or "")
    hr_strong = mean_hr is not None and float(mean_hr) >= (
        STRONG_TEST_MIN_LTHR_RATIO * reference_lthr
    )
    return detection.startswith("device_lap_") or (
        detection.startswith("continuous_") and hr_strong
    )


def _best20_candidates(
    month: date,
    acts: list[ActivityEvidence],
    reference_lthr: float | None = None,
    require_test_validation: bool = False,
) -> list[Candidate]:
    """E1 y E4: mejores 20 min (GAP y potencia) × 0,95 en carreras al aire libre."""
    out = []
    for kind, attr, unit, method, conf in (
        (
            "ftp_pace_mps",
            "best_gap_20min",
            "m/s",
            "gap_20min_continuous_x0.95_90d",
            0.5,
        ),
        ("ftp_power_w", "best_power_20min", "W", "power_20min_x0.95_90d", 0.6),
    ):
        entries: list[ActivityEvidence] = []
        for e in acts:
            value = getattr(e, attr)
            eligible = e.is_road_run if kind == "ftp_pace_mps" else e.is_outdoor_run
            if not eligible or not value:
                continue
            detail = e.best_gap_20min_evidence if kind == "ftp_pace_mps" else {}
            if kind == "ftp_pace_mps" and require_test_validation:
                mean_hr = detail.get("mean_hr_final_bpm")
                if mean_hr is None:
                    mean_hr = detail.get("mean_hr_bpm")
                if (
                    reference_lthr is None
                    or mean_hr is None
                    or mean_hr < TEST_MIN_LTHR_RATIO * reference_lthr
                ):
                    continue
            entries.append(e)
        if not entries:
            continue

        strong_tests = 0
        if kind == "ftp_pace_mps" and require_test_validation:
            strong_tests = sum(
                1
                for e in entries
                if is_strong_test_evidence(e.best_gap_20min_evidence, reference_lthr)
            )
        best_ev = max(entries, key=lambda e: getattr(e, attr) or 0)
        best_is_strong = (
            kind == "ftp_pace_mps"
            and require_test_validation
            and is_strong_test_evidence(best_ev.best_gap_20min_evidence, reference_lthr)
        )
        min_required = 1 if best_is_strong else MIN_20MIN_ACTIVITIES
        if len(entries) < min_required:
            continue
        best = float(getattr(best_ev, attr))
        evidence: dict[str, Any] = {
            "n_activities": len(entries),
            "strong_test_activities": strong_tests,
            "min_required_activities": min_required,
            "best_20min": round(best, 4),
            "best_day": best_ev.day.isoformat(),
        }
        confidence = conf
        if kind == "ftp_pace_mps":
            evidence.update(best_ev.best_gap_20min_evidence)
            evidence["hr_validated"] = bool(require_test_validation and reference_lthr is not None)
            mean_hr = evidence.get("mean_hr_final_bpm") or evidence.get("mean_hr_bpm")
            if reference_lthr is not None:
                evidence["reference_lthr_bpm"] = round(reference_lthr, 1)
                evidence["min_lthr_ratio"] = TEST_MIN_LTHR_RATIO
                if mean_hr is not None:
                    evidence["hr_lthr_ratio"] = round(float(mean_hr) / reference_lthr, 3)
            confidence = {
                "device_lap_30min": 0.85,
                "device_lap_20min": 0.8,
                "continuous_30min": 0.65,
                "continuous_20min": 0.55,
            }.get(str(evidence.get("test_detection") or ""), 0.45)
            if evidence["hr_validated"]:
                confidence = min(0.9, confidence + 0.05)
        out.append(
            Candidate(
                kind,
                month,
                round(best * FTP_FROM_20MIN, 4 if unit == "m/s" else 1),
                unit,
                method,
                "derived",
                confidence,
                evidence,
            )
        )
    return out


def _last(values: dict[date, float]) -> float | None:
    return values[max(values)] if values else None


def _pace_candidate(month: date, acts: list[ActivityEvidence], lthr: float) -> Candidate | None:
    speeds: list[float] = []
    for e in acts:
        if e.is_road_run and e.t_s is not None and e.hr_bpm is not None and e.speed_mps is not None:
            speeds += threshold_pace_segments(e.t_s, e.hr_bpm, e.speed_mps, lthr)
    if len(speeds) < PACE_MIN_SEGMENTS:
        return None
    return Candidate(
        "ftp_pace_mps",
        month,
        round(float(median(speeds)), 4),
        "m/s",
        "lthr_segments_90d",
        "derived",
        0.6,
        {"n_segments": len(speeds), "lthr_bpm": lthr},
    )


def _pick(cands: list[Candidate], kind: str) -> Candidate | None:
    order = PREFERENCE.get(kind, [])

    def rank(c: Candidate) -> int:
        return order.index(c.method) if c.method in order else order.index(c.source)

    ranked = sorted((c for c in cands if c.method in order or c.source in order), key=rank)
    return ranked[0] if ranked else None


def _changed(kind: str, old: float, new: float) -> bool:
    if kind in MIN_CHANGE_ABS:
        return abs(new - old) >= MIN_CHANGE_ABS[kind]
    return abs(new - old) >= MIN_CHANGE_REL * abs(old)


def select_effective(candidates: Iterable[Candidate]) -> list[Candidate]:
    """D1 + D7: un valor por mes según preferencia, versionado solo si cambia."""
    by_key: dict[tuple[str, date], list[Candidate]] = {}
    for c in candidates:
        by_key.setdefault((c.kind, c.valid_from), []).append(c)
    effective: list[Candidate] = []
    last: dict[str, Candidate] = {}
    for kind, month in sorted(by_key):
        pick = _pick(by_key[(kind, month)], kind)
        if pick is None:
            continue
        prev = last.get(kind)
        if prev is None or _changed(kind, prev.value, pick.value):
            effective.append(pick)
            last[kind] = pick
    return effective
