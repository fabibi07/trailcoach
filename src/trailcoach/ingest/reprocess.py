"""Rebuild derived source data from stored raw records.

Raw data first: when a parser learns to extract new information, existing
activities are updated from their immutable `RawFile` instead of being
re-imported. Metrics/zone times are rebuilt from RAW; `backfill_stream_quality`
applies validaciones posteriores sobre la copia normalizada, nunca sobre RAW.
"""

import uuid
from dataclasses import dataclass, field

import polars as pl
from sqlalchemy.orm import Session

from trailcoach.core.config import settings
from trailcoach.db.models import (
    Activity,
    ActivitySourceMetric,
    ActivityStreamSet,
    ActivityZoneTime,
    RawFile,
    SourceActivity,
)
from trailcoach.ingest.orchestrator import add_payload_metrics
from trailcoach.ingest.quality import STREAM_FLAGS, assess_stream_rows, merge_quality_flags
from trailcoach.ingest.raw_store import RawStore
from trailcoach.sources.provider import SourceProvider


@dataclass
class ReprocessSummary:
    source: str
    processed: int = 0
    skipped: int = 0
    failed: int = 0
    metrics: int = 0
    zone_times: int = 0
    errors: list[str] = field(default_factory=list)


def reprocess_activity_metrics(
    db: Session,
    provider: SourceProvider,
    athlete_id: uuid.UUID,
    raw_store: RawStore | None = None,
) -> ReprocessSummary:
    """Replace metrics/zone times of every linked source activity from its raw file."""
    store = raw_store or RawStore()
    summary = ReprocessSummary(source=provider.source)
    source_activities = (
        db.query(SourceActivity)
        .filter(
            SourceActivity.athlete_id == athlete_id,
            SourceActivity.source == provider.source,
            SourceActivity.canonical_activity_id.is_not(None),
        )
        .all()
    )
    for sa in source_activities:
        raw_id = sa.fit_raw_file_id or sa.summary_raw_file_id
        raw = db.get(RawFile, raw_id) if raw_id else None
        if raw is None or sa.canonical_activity_id is None:
            summary.skipped += 1
            continue
        savepoint = db.begin_nested()
        try:
            payload = provider.payload_from_raw(store.read_bytes(raw), sa.source_activity_id)
            if payload is None:
                summary.skipped += 1
                savepoint.commit()
                continue
            db.query(ActivitySourceMetric).filter_by(source_activity_id=sa.id).delete()
            db.query(ActivityZoneTime).filter_by(source_activity_id=sa.id).delete()
            n_metrics, n_zones = add_payload_metrics(db, payload, sa, sa.canonical_activity_id)
            db.flush()
            savepoint.commit()
        except Exception as exc:  # noqa: BLE001 - one bad raw file must not abort the batch
            savepoint.rollback()
            summary.failed += 1
            summary.errors.append(f"{sa.source_activity_id}: {exc}")
            continue
        summary.processed += 1
        summary.metrics += n_metrics
        summary.zone_times += n_zones
    return summary


@dataclass
class QualityBackfillSummary:
    """Resultado de revalidar streams normalizados ya persistidos."""

    processed: int = 0
    changed: int = 0
    missing_files: int = 0
    corrected_hr: int = 0
    corrected_speed: int = 0
    flagged_activities: int = 0
    timezone_marked: int = 0
    errors: list[str] = field(default_factory=list)


def _rewrite_rows(path, rows: list[dict]) -> None:
    """Reescribe un parquet normalizado preservando sus columnas visibles."""
    df = pl.DataFrame(rows)
    df.write_parquet(path)


def _needs_correction(current: list[dict], corrected: list[dict]) -> bool:
    if len(current) != len(corrected):
        return True
    for current_row, corrected_row in zip(current, corrected, strict=True):
        for channel in ("hr_bpm", "speed_mps"):
            if current_row.get(channel) is not None and corrected_row.get(channel) is None:
                return True
    return False


def backfill_stream_quality(
    db: Session,
    athlete_id: uuid.UUID,
    providers: dict[str, SourceProvider] | None = None,
) -> QualityBackfillSummary:
    """Aplica validación P2 a streams normalizados existentes.

    Esta operación no altera RAW. Cuando el provider puede reconstruir el
    stream desde su RAW inmutable, usa esa reconstrucción como evidencia para
    que el backfill sea idempotente; reescribe solo el parquet normalizado si
    hay valores imposibles que enmascarar y actualiza `gap_summary`, flags y
    calidad en las filas ya normalizadas.
    """
    summary = QualityBackfillSummary()
    rows = (
        db.query(ActivityStreamSet, Activity, SourceActivity)
        .join(Activity, Activity.id == ActivityStreamSet.activity_id)
        .outerjoin(SourceActivity, SourceActivity.id == ActivityStreamSet.source_activity_id)
        .filter(Activity.athlete_id == athlete_id)
        .all()
    )
    for stream_set, activity, source_activity in rows:
        path = settings.processed_root_path / stream_set.storage_path
        if not path.exists():
            summary.missing_files += 1
            continue
        try:
            normalized_rows = pl.read_parquet(path).to_dicts()
            rows_for_quality = normalized_rows
            provider = None
            if providers and source_activity is not None:
                provider = providers.get(source_activity.source)
            if provider is not None and source_activity is not None:
                raw_id = source_activity.fit_raw_file_id or source_activity.summary_raw_file_id
                raw = db.get(RawFile, raw_id) if raw_id else None
                if raw is not None:
                    payload = provider.payload_from_raw(
                        RawStore().read_bytes(raw), source_activity.source_activity_id
                    )
                    if payload is not None and payload.stream_rows:
                        # Evaluar la reconstrucción del RAW hace el backfill
                        # idempotente: las correcciones previas no esconden el
                        # artefacto original. El RAW solo se lee, nunca se escribe.
                        rows_for_quality = payload.stream_rows
            assessment = assess_stream_rows(rows_for_quality, sport=activity.sport)
            hr_corr = int(assessment.gap_summary["heart_rate"]["corrected"])
            speed_corr = int(assessment.gap_summary["gps_speed"]["corrected"])
            if (hr_corr or speed_corr) and _needs_correction(normalized_rows, assessment.rows):
                _rewrite_rows(path, assessment.rows)
                summary.changed += 1
            summary.corrected_hr += hr_corr
            summary.corrected_speed += speed_corr
            stream_set.gap_summary = assessment.gap_summary

            if source_activity is not None:
                preserved = [
                    f for f in (source_activity.quality_flags or []) if f not in STREAM_FLAGS
                ]
                source_activity.quality_flags = merge_quality_flags(preserved, assessment.flags)
                source_activity.data_quality = assessment.data_quality

            if source_activity is not None and source_activity.source == activity.primary_source:
                preserved = [f for f in (activity.quality_flags or []) if f not in STREAM_FLAGS]
                activity.quality_flags = merge_quality_flags(preserved, assessment.flags)
                activity.data_quality = assessment.data_quality
                if assessment.flags:
                    summary.flagged_activities += 1
            summary.processed += 1
        except Exception as exc:  # noqa: BLE001 - un stream malo no aborta el lote
            summary.errors.append(f"{stream_set.storage_path}: {exc}")

    # El huso horario no depende del stream: se reconstruye comparando cada
    # actividad con la anterior. Es informativo porque puede ser viaje real o
    # cambio de horario de verano, no necesariamente un error.
    activities = (
        db.query(Activity)
        .filter(Activity.athlete_id == athlete_id)
        .order_by(Activity.start_time_utc)
        .all()
    )
    previous_tz: str | None = None
    for activity in activities:
        timezone_flags: list[str] = []
        if activity.tz is None:
            timezone_flags.append("timezone_missing")
        elif previous_tz is not None and activity.tz != previous_tz:
            timezone_flags.append("timezone_changed")
        if activity.tz is not None:
            previous_tz = activity.tz
        if not timezone_flags:
            continue
        before = list(activity.quality_flags or [])
        activity.quality_flags = merge_quality_flags(before, timezone_flags)
        if activity.quality_flags != before:
            summary.timezone_marked += 1
        primary_source = (
            db.query(SourceActivity)
            .filter_by(canonical_activity_id=activity.id, source=activity.primary_source)
            .first()
        )
        if primary_source is not None:
            primary_source.quality_flags = merge_quality_flags(
                primary_source.quality_flags, timezone_flags
            )
    db.flush()
    return summary
