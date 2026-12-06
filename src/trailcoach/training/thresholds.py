"""Versioned athlete thresholds."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import cast
from uuid import UUID

import numpy as np
import polars as pl
from sqlalchemy.orm import Session

from trailcoach.core.config import settings
from trailcoach.db.models import (
    Activity,
    ActivityInterval,
    ActivitySourceMetric,
    ActivityStreamSet,
    AthleteSourceAccount,
    AthleteThreshold,
    ThresholdEstimate,
    WellnessDaily,
)
from trailcoach.sources.priority import resolve_source_for_metric
from trailcoach.training.grade import add_grade_to_dataframe, grade_adjusted_speed
from trailcoach.training.threshold_estimation import (
    DEVICE_METRICS,
    ActivityEvidence,
    Candidate,
    EstimationResult,
    best_gap_20min_detail,
    best_power_20min,
    detect_lap_test,
    estimate,
    hr_summary,
    zones_seed_values,
)

AUTO_SOURCES = ("derived", "device", "device_settings")
STALE_THRESHOLD_KINDS = ("ftp_pace_mps", "lthr_bpm")


def stale_thresholds(
    db: Session,
    athlete_id: UUID,
    as_of: date | None = None,
    max_age_weeks: int | None = None,
) -> list[dict[str, object]]:
    """Umbrales activos cuya fecha de inicio supera la antigüedad configurada."""
    day = as_of or date.today()
    max_age = max_age_weeks if max_age_weeks is not None else settings.stale_threshold_weeks
    rows = []
    for kind in STALE_THRESHOLD_KINDS:
        threshold = get_thresholds(db, athlete_id, day).get(kind)
        if threshold is None:
            continue
        age_days = (day - threshold.valid_from).days
        if age_days <= max_age * 7:
            continue
        rows.append(
            {
                "kind": kind,
                "valid_from": threshold.valid_from.isoformat(),
                "age_weeks": round(age_days / 7, 1),
                "source": threshold.source,
                "value": float(threshold.value),
                "unit": threshold.unit,
            }
        )
    return rows


def get_thresholds(
    db: Session,
    athlete_id: UUID,
    as_of: date,
) -> dict[str, AthleteThreshold]:
    """Return the latest active threshold for each kind on a given date."""
    rows = (
        db.query(AthleteThreshold)
        .filter(
            AthleteThreshold.athlete_id == athlete_id,
            AthleteThreshold.valid_from <= as_of,
            (AthleteThreshold.valid_to.is_(None)) | (AthleteThreshold.valid_to >= as_of),
        )
        .order_by(AthleteThreshold.kind, AthleteThreshold.valid_from.desc())
        .all()
    )
    latest: dict[str, AthleteThreshold] = {}
    for row in rows:
        if row.kind not in latest:
            latest[row.kind] = row
    return latest


def get_threshold_value(
    db: Session,
    athlete_id: UUID,
    kind: str,
    as_of: date,
    default: float | None = None,
) -> float | None:
    """Return a single threshold value as a float, or default if missing."""
    threshold = (
        db.query(AthleteThreshold)
        .filter(
            AthleteThreshold.athlete_id == athlete_id,
            AthleteThreshold.kind == kind,
            AthleteThreshold.valid_from <= as_of,
            (AthleteThreshold.valid_to.is_(None)) | (AthleteThreshold.valid_to >= as_of),
        )
        .order_by(AthleteThreshold.valid_from.desc())
        .first()
    )
    if threshold is None:
        return default
    return float(threshold.value)


def set_threshold(
    db: Session,
    athlete_id: UUID,
    kind: str,
    value: float,
    unit: str,
    valid_from: date,
    source: str = "manual",
    notes: str | None = None,
    confidence: float | None = None,
) -> AthleteThreshold:
    """Insert a new versioned threshold and close the previous open one.

    Si ya existe un umbral del mismo tipo y fecha efectiva, lo actualiza en
    vez de chocar con la restricción única (upsert, como documenta el CLI).
    """
    same_day = (
        db.query(AthleteThreshold)
        .filter(
            AthleteThreshold.athlete_id == athlete_id,
            AthleteThreshold.kind == kind,
            AthleteThreshold.valid_from == valid_from,
        )
        .first()
    )
    if same_day is not None:
        # un umbral manual jamás se sobrescribe con uno automático
        if same_day.source not in AUTO_SOURCES and source in AUTO_SOURCES:
            return same_day
        same_day.value = value
        same_day.unit = unit
        same_day.source = source
        same_day.notes = notes
        same_day.confidence = confidence
        db.flush()
        return same_day

    prev = (
        db.query(AthleteThreshold)
        .filter(
            AthleteThreshold.athlete_id == athlete_id,
            AthleteThreshold.kind == kind,
            AthleteThreshold.valid_to.is_(None),
            AthleteThreshold.valid_from < valid_from,
        )
        .order_by(AthleteThreshold.valid_from.desc())
        .first()
    )
    if prev is not None:
        prev.valid_to = valid_from - timedelta(days=1)

    threshold = AthleteThreshold(
        athlete_id=athlete_id,
        kind=kind,
        valid_from=valid_from,
        value=value,
        unit=unit,
        source=source,
        notes=notes,
        confidence=confidence,
    )
    db.add(threshold)
    db.flush()
    return threshold


# ---------------------------------------------------------------------------
# Estimación automática (P0.3)
# ---------------------------------------------------------------------------
@dataclass
class ThresholdApplySummary:
    result: EstimationResult
    written: list[Candidate] = field(default_factory=list)
    blocked_by_manual: int = 0
    applied: bool = False


def _activity_day(activity: Activity) -> date:
    return (activity.start_time_local or activity.start_time_utc).date()


def _read_stream(path: str) -> pl.DataFrame | None:
    full = settings.processed_root_path / path
    if not full.exists():
        return None
    df = pl.read_parquet(full)
    if "t_s" not in df.columns:
        return None
    df = add_grade_to_dataframe(df)
    for col in ("hr_bpm", "speed_mps", "power_w", "grade_pct"):
        if col not in df.columns:
            df = df.with_columns(pl.lit(None, dtype=pl.Float64).alias(col))
    df = df.with_columns(
        pl.struct("speed_mps", "grade_pct")
        .map_elements(
            lambda r: grade_adjusted_speed(r["speed_mps"], r["grade_pct"]),
            return_dtype=pl.Float64,
        )
        .alias("gap_mps")
    )
    cols = ("t_s", "hr_bpm", "speed_mps", "gap_mps", "power_w")
    return df.select(*cols).drop_nulls(["t_s"]).sort("t_s")


def _arr(df: pl.DataFrame, col: str) -> np.ndarray:
    return cast(np.ndarray, df[col].cast(pl.Float64).fill_null(np.nan).to_numpy())


def device_zone_seed(db: Session, athlete_id: UUID) -> dict[str, float]:
    """Valores semilla desde las zonas FC del dispositivo capturadas en sync."""
    account = (
        db.query(AthleteSourceAccount)
        .filter(
            AthleteSourceAccount.athlete_id == athlete_id,
            AthleteSourceAccount.source == "garmin_connect",
        )
        .first()
    )
    if account is None:
        return {}
    stored = (account.cursor_json or {}).get("device_hr_zones") or {}
    zones = stored.get("zones") or []
    return zones_seed_values(zones)


def collect_threshold_inputs(
    db: Session, athlete_id: UUID
) -> tuple[list[ActivityEvidence], dict[date, float]]:
    """Reúne la evidencia por actividad y la FC de reposo diaria del atleta."""
    activities = db.query(Activity).filter(Activity.athlete_id == athlete_id).all()
    device: dict[UUID, dict[str, float]] = {}
    rows = (
        db.query(
            ActivitySourceMetric.activity_id,
            ActivitySourceMetric.metric,
            ActivitySourceMetric.value,
        )
        .join(Activity, Activity.id == ActivitySourceMetric.activity_id)
        .filter(
            Activity.athlete_id == athlete_id,
            ActivitySourceMetric.metric.in_(list(DEVICE_METRICS.values())),
        )
        .all()
    )
    for activity_id, metric, value in rows:
        device.setdefault(activity_id, {})[metric] = float(value)
    streams: dict[UUID, str] = {}
    for ss in (
        db.query(ActivityStreamSet)
        .join(Activity, Activity.id == ActivityStreamSet.activity_id)
        .filter(Activity.athlete_id == athlete_id)
        .order_by(ActivityStreamSet.created_at)
    ):
        streams.setdefault(ss.activity_id, ss.storage_path)

    laps: dict[UUID, list[tuple[float, float]]] = {}
    lap_rows = (
        db.query(ActivityInterval.activity_id, ActivityInterval.start_s, ActivityInterval.end_s)
        .join(Activity, Activity.id == ActivityInterval.activity_id)
        .filter(Activity.athlete_id == athlete_id, ActivityInterval.kind == "device_lap")
        .all()
    )
    for activity_id, start_s, end_s in lap_rows:
        if start_s is not None and end_s is not None:
            laps.setdefault(activity_id, []).append((float(start_s), float(end_s)))

    evidence: list[ActivityEvidence] = []
    for activity in activities:
        ev = ActivityEvidence(
            day=_activity_day(activity),
            sport=activity.sport,
            sub_sport=activity.sub_sport,
            device=device.get(activity.id, {}),
        )
        path = streams.get(activity.id)
        df = _read_stream(path) if ev.is_run and path else None
        if df is not None and df.height > 1:
            t = _arr(df, "t_s")
            hr = _arr(df, "hr_bpm")
            if np.isfinite(hr).any():
                ok = np.isfinite(hr)
                ev.max_hr_30s, ev.best_hr_20min = hr_summary(t[ok], hr[ok])
            speed = _arr(df, "speed_mps")
            if ev.is_outdoor_run:
                detail = best_gap_20min_detail(t, speed, _arr(df, "gap_mps"), hr)
                if detail is not None:
                    ev.best_gap_20min = detail.mean
                    detail_evidence = detail.as_evidence()
                    lap_kind = detect_lap_test(
                        detail.start_s,
                        detail.end_s,
                        laps.get(activity.id, []),
                    )
                    if lap_kind is not None:
                        detail_evidence["test_detection"] = lap_kind
                    ev.best_gap_20min_evidence = detail_evidence
                ev.best_power_20min = best_power_20min(t, _arr(df, "power_w"))
            if ev.is_road_run and np.isfinite(hr).any():
                ok = np.isfinite(hr)
                ev.t_s, ev.hr_bpm, ev.speed_mps = t[ok], hr[ok], speed[ok]
        evidence.append(ev)

    wellness = (
        db.query(WellnessDaily.date, WellnessDaily.source, WellnessDaily.resting_hr)
        .filter(WellnessDaily.athlete_id == athlete_id, WellnessDaily.resting_hr.isnot(None))
        .all()
    )
    source = resolve_source_for_metric(
        db, athlete_id, "resting_hr", sorted({r.source for r in wellness})
    )
    resting = {r.date: float(r.resting_hr) for r in wellness if r.source == source}
    return evidence, resting


def estimate_and_apply(
    db: Session,
    athlete_id: UUID,
    apply: bool = False,
    stale_weeks: int | None = None,
) -> ThresholdApplySummary:
    """Estima umbrales y, con `apply`, guarda candidatos y umbrales efectivos.

    Es idempotente: reemplaza solo lo generado automáticamente (`AUTO_SOURCES`).
    Un umbral manual (u otro origen) gana desde su `valid_from` en adelante.
    """
    result = estimate(
        *collect_threshold_inputs(db, athlete_id),
        device_zone_values=device_zone_seed(db, athlete_id),
    )
    summary = ThresholdApplySummary(result=result)
    manual_rows = (
        db.query(AthleteThreshold)
        .filter(
            AthleteThreshold.athlete_id == athlete_id,
            AthleteThreshold.source.notin_(AUTO_SOURCES),
        )
        .all()
    )
    manual_first: dict[str, date] = {}
    for row in manual_rows:
        if row.kind not in manual_first or row.valid_from < manual_first[row.kind]:
            manual_first[row.kind] = row.valid_from
    by_kind: dict[str, list[Candidate]] = {}
    for c in result.effective:
        if c.valid_from >= manual_first.get(c.kind, date.max):
            summary.blocked_by_manual += 1
            continue
        by_kind.setdefault(c.kind, []).append(c)
    summary.written = [c for kind in sorted(by_kind) for c in by_kind[kind]]

    stale_limit = stale_weeks if stale_weeks is not None else settings.stale_threshold_weeks
    today = date.today()
    for kind in STALE_THRESHOLD_KINDS:
        active_manual = [
            row
            for row in manual_rows
            if row.kind == kind
            and row.valid_from <= today
            and (row.valid_to is None or row.valid_to >= today)
        ]
        if active_manual:
            row = max(active_manual, key=lambda r: r.valid_from)
            valid_from, source = row.valid_from, row.source
        else:
            automatic = [c for c in summary.written if c.kind == kind and c.valid_from <= today]
            if not automatic:
                continue
            candidate = max(automatic, key=lambda c: c.valid_from)
            valid_from, source = candidate.valid_from, candidate.source
        age_days = (today - valid_from).days
        if age_days > stale_limit * 7:
            result.warnings.append(
                f"{kind} tiene {age_days / 7:.1f} semanas sin renovarse "
                f"(desde {valid_from}, fuente {source})"
            )
    if not apply:
        return summary

    db.query(ThresholdEstimate).filter(ThresholdEstimate.athlete_id == athlete_id).delete(
        synchronize_session=False
    )
    db.query(AthleteThreshold).filter(
        AthleteThreshold.athlete_id == athlete_id, AthleteThreshold.source.in_(AUTO_SOURCES)
    ).delete(synchronize_session=False)
    for c in result.candidates:
        db.add(
            ThresholdEstimate(
                athlete_id=athlete_id,
                kind=c.kind,
                valid_from=c.valid_from,
                value=c.value,
                unit=c.unit,
                method=c.method,
                source=c.source,
                confidence=c.confidence,
                evidence=c.evidence,
            )
        )
    for kind, rows_k in by_kind.items():
        for i, c in enumerate(rows_k):
            if i + 1 < len(rows_k):
                valid_to: date | None = rows_k[i + 1].valid_from - timedelta(days=1)
            elif kind in manual_first:
                valid_to = manual_first[kind] - timedelta(days=1)
            else:
                valid_to = None
            db.add(
                AthleteThreshold(
                    athlete_id=athlete_id,
                    kind=kind,
                    valid_from=c.valid_from,
                    valid_to=valid_to,
                    value=c.value,
                    unit=c.unit,
                    source=c.source,
                    confidence=c.confidence,
                    notes=c.method,
                )
            )
    db.flush()
    summary.applied = True
    return summary
