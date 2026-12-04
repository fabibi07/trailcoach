"""Validación de calidad de series normalizadas.

Los detectores son heurísticas conservadoras: no reinterpretan el RAW ni
deciden por el atleta. Producen flags explicables, un resumen trazable en
`gap_summary` y correcciones mínimas sobre la copia normalizada (por ejemplo,
valores fisiológicamente imposibles), dejando el archivo RAW intacto.
"""

from dataclasses import dataclass, field
from statistics import median
from typing import Any

QUALITY_VERSION = "p2.1"

HR_MIN_BPM = 30.0
HR_MAX_BPM = 220.0
HR_MAX_JUMP_BMPS = 8.0  # bpm por segundo; coincide con la guarda de umbrales
SPEED_MAX_MPS = 7.0
SPEED_HARD_MAX_MPS = 8.0
SPEED_MAX_ACCEL_MPS2 = 3.0
LONG_PAUSE_S = 300.0
TIME_GAP_S = 30.0

SEVERE_FLAGS = {"hr_spikes", "gps_jumps", "possible_cadence_lock"}
STREAM_FLAGS = SEVERE_FLAGS | {"long_pause", "frequent_pauses"}


@dataclass
class StreamQualityAssessment:
    """Resultado de validar y corregir mínimamente una serie normalizada."""

    rows: list[dict[str, Any]]
    flags: list[str] = field(default_factory=list)
    data_quality: str = "authoritative"
    gap_summary: dict[str, Any] = field(default_factory=dict)


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value:  # NaN
        return None
    return float(value)


def _corr(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3 or len(ys) != n:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 0 or vy <= 0:
        return None
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    return float(cov / ((vx * vy) ** 0.5))


def _rounded(value: float | None, digits: int = 4) -> float | None:
    return round(value, digits) if value is not None else None


def _time_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    times = [_num(r.get("t_s")) for r in rows]
    pairs = [
        (a, b)
        for a, b in zip(times, times[1:], strict=False)
        if a is not None and b is not None
    ]
    diffs = [b - a for a, b in pairs if b > a]
    nominal_interval = median(diffs) if diffs else None
    gap_threshold = max(TIME_GAP_S, (nominal_interval or 1.0) * 2.5)
    gaps = [d for d in diffs if d >= gap_threshold]
    span = None
    if times and times[0] is not None and times[-1] is not None:
        span = times[-1] - times[0]
    return {
        "samples": len(rows),
        "duration_s": _rounded(span, 1),
        "nominal_interval_s": _rounded(nominal_interval, 2),
        "time_gaps": {
            "threshold_s": _rounded(gap_threshold, 2),
            "count": len(gaps),
            "total_s": _rounded(sum(gaps), 1) if gaps else 0.0,
            "longest_s": _rounded(max(gaps), 1) if gaps else 0.0,
        },
    }


def _validate_hr(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = present = missing = out_of_range = corrected = rapid_jumps = 0
    samples: list[tuple[float, float]] = []
    for row in rows:
        total += 1
        hr = _num(row.get("hr_bpm"))
        t = _num(row.get("t_s"))
        if hr is None:
            missing += 1
            continue
        present += 1
        if hr < HR_MIN_BPM or hr > HR_MAX_BPM:
            out_of_range += 1
            corrected += 1
            row["hr_bpm"] = None
            continue
        if t is not None:
            samples.append((t, hr))

    for (pt, phr), (t, hr) in zip(samples, samples[1:], strict=False):
        dt = t - pt
        if 0 < dt <= TIME_GAP_S and abs(hr - phr) / dt > HR_MAX_JUMP_BMPS:
            rapid_jumps += 1

    isolated_spikes = 0
    for (t0, h0), (t1, h1), (t2, h2) in zip(
        samples, samples[1:], samples[2:], strict=False
    ):
        dt_in = t1 - t0
        dt_out = t2 - t1
        if not (0 < dt_in <= TIME_GAP_S and 0 < dt_out <= TIME_GAP_S):
            continue
        enters_fast = abs(h1 - h0) / dt_in > HR_MAX_JUMP_BMPS
        exits_fast = abs(h2 - h1) / dt_out > HR_MAX_JUMP_BMPS
        returns_near_baseline = abs(h2 - h0) <= HR_MAX_JUMP_BMPS
        if enters_fast and exits_fast and returns_near_baseline:
            isolated_spikes += 1

    return {
        "samples": total,
        "present": present,
        "missing": missing,
        "out_of_range_corrected": out_of_range,
        "corrected": corrected,
        "rapid_jumps": rapid_jumps,
        "isolated_spikes": isolated_spikes,
    }


def _validate_speed(rows: list[dict[str, Any]], sport: str | None = None) -> dict[str, Any]:
    hard_max = SPEED_HARD_MAX_MPS
    if sport in {"walking", "hiking"}:
        hard_max = 5.0
    elif sport in {"running", "trail_running"}:
        hard_max = SPEED_MAX_MPS
    present = missing = impossible = corrected = fast = accel_violations = 0
    previous: tuple[float, float] | None = None
    for row in rows:
        speed = _num(row.get("speed_mps"))
        t = _num(row.get("t_s"))
        if speed is None:
            missing += 1
            continue
        present += 1
        if speed < 0 or speed > hard_max:
            impossible += 1
            corrected += 1
            row["speed_mps"] = None
            continue
        if speed > SPEED_MAX_MPS:
            fast += 1
        if t is not None and previous is not None:
            pt, pspeed = previous
            dt = t - pt
            if 0 < dt <= 10 and abs(speed - pspeed) / dt > SPEED_MAX_ACCEL_MPS2:
                accel_violations += 1
        if t is not None:
            previous = (t, speed)
    return {
        "present": present,
        "missing": missing,
        "hard_max_mps": hard_max,
        "over_7mps": fast,
        "impossible_corrected": impossible,
        "acceleration_violations": accel_violations,
        "corrected": corrected,
    }


def _cadence_lock(rows: list[dict[str, Any]]) -> dict[str, Any]:
    pairs: list[tuple[float, float, float]] = []
    for row in rows:
        hr = _num(row.get("hr_bpm"))
        cadence = _num(row.get("cadence_spm"))
        t = _num(row.get("t_s"))
        if hr is None or cadence is None or t is None:
            continue
        if 80 <= hr <= 210 and 120 <= cadence <= 220:
            pairs.append((t, hr, cadence))
    if len(pairs) < 120 or (pairs[-1][0] - pairs[0][0]) < 600:
        return {"evaluated": False, "paired_samples": len(pairs)}

    hrs = [p[1] for p in pairs]
    cadences = [p[2] for p in pairs]
    corr = _corr(hrs, cadences)
    diff_corr = _corr(
        [b - a for a, b in zip(hrs, hrs[1:], strict=False)],
        [b - a for a, b in zip(cadences, cadences[1:], strict=False)],
    )
    mean_abs_diff = sum(abs(h - c) for h, c in zip(hrs, cadences, strict=True)) / len(hrs)
    ratio = (sum(hrs) / len(hrs)) / (sum(cadences) / len(cadences))
    suspected = bool(
        corr is not None
        and diff_corr is not None
        and corr >= 0.85
        and diff_corr >= 0.75
        and 0.93 <= ratio <= 1.07
        and mean_abs_diff <= 12.0
    )

    # Cadence lock suele ser un episodio dentro de la sesión, no toda la
    # actividad. Buscar tramos continuos de al menos 5 min donde ambas series
    # quedan numéricamente pegadas y además covarían.
    episodes: list[list[tuple[float, float, float]]] = []
    current: list[tuple[float, float, float]] = []
    for item in pairs:
        _, hr, cadence = item
        close = abs(hr - cadence) <= 12.0 and 0.93 <= hr / cadence <= 1.07
        if close:
            current.append(item)
            continue
        if current:
            episodes.append(current)
        current = []
    if current:
        episodes.append(current)

    longest_episode_s = 0.0
    episode_suspected = False
    for episode in episodes:
        episode_duration = episode[-1][0] - episode[0][0]
        longest_episode_s = max(longest_episode_s, episode_duration)
        if episode_duration < 300 or len(episode) < 60:
            continue
        ep_hr = [p[1] for p in episode]
        ep_cad = [p[2] for p in episode]
        ep_corr = _corr(ep_hr, ep_cad)
        ep_diff_corr = _corr(
            [b - a for a, b in zip(ep_hr, ep_hr[1:], strict=False)],
            [b - a for a, b in zip(ep_cad, ep_cad[1:], strict=False)],
        )
        ep_mean_diff = sum(abs(h - c) for h, c in zip(ep_hr, ep_cad, strict=True)) / len(ep_hr)
        if (
            ep_corr is not None
            and ep_diff_corr is not None
            and ep_corr >= 0.70
            and ep_diff_corr >= 0.50
            and ep_mean_diff <= 8.0
        ):
            episode_suspected = True
    suspected = suspected or episode_suspected
    return {
        "evaluated": True,
        "paired_samples": len(pairs),
        "correlation": _rounded(corr),
        "diff_correlation": _rounded(diff_corr),
        "mean_abs_difference": _rounded(mean_abs_diff, 2),
        "hr_cadence_ratio": _rounded(ratio),
        "longest_close_episode_s": _rounded(longest_episode_s, 1),
        "episode_suspected": episode_suspected,
        "suspected": suspected,
    }


def assess_stream_rows(
    rows: list[dict[str, Any]], sport: str | None = None
) -> StreamQualityAssessment:
    """Valida una copia normalizada del stream y devuelve flags + correcciones.

    Las correcciones son deliberadamente mínimas: solo se enmascaran valores
    imposibles. Los artefactos probables pero ambiguos (cadence lock, saltos
    de FC plausibles) quedan marcados para que el motor y la UI los traten con
    menor confianza sin inventar valores de reemplazo.
    """
    corrected_rows = [dict(row) for row in rows]
    time_info = _time_summary(corrected_rows)
    hr_info = _validate_hr(corrected_rows)
    speed_info = _validate_speed(corrected_rows, sport)
    cadence_info = _cadence_lock(corrected_rows)

    flags: set[str] = set()
    gaps = time_info["time_gaps"]
    if gaps["longest_s"] and gaps["longest_s"] >= LONG_PAUSE_S:
        flags.add("long_pause")
    if gaps["count"] >= 5 and gaps["total_s"] >= 600:
        flags.add("frequent_pauses")
    if hr_info["isolated_spikes"] >= 2 or hr_info["out_of_range_corrected"] >= 3:
        flags.add("hr_spikes")
    if (
        speed_info["over_7mps"] + speed_info["impossible_corrected"] >= 3
        or speed_info["acceleration_violations"] >= 5
    ):
        flags.add("gps_jumps")
    if cadence_info.get("suspected"):
        flags.add("possible_cadence_lock")

    ordered_flags = sorted(flags)
    summary = {
        "quality_version": QUALITY_VERSION,
        "sport": sport,
        **time_info,
        "heart_rate": hr_info,
        "gps_speed": speed_info,
        "cadence_lock": cadence_info,
        "flags": ordered_flags,
    }
    return StreamQualityAssessment(
        rows=corrected_rows,
        flags=ordered_flags,
        data_quality="degraded" if flags & SEVERE_FLAGS else "authoritative",
        gap_summary=summary,
    )


def merge_quality_flags(existing: list[str] | None, new: list[str]) -> list[str]:
    """Combina flags preservando el orden inicial y sin duplicar."""
    merged = list(existing or [])
    for flag in new:
        if flag not in merged:
            merged.append(flag)
    return merged
