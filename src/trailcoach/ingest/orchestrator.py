"""Provider-agnostic ingestion orchestrator.

Runs one `SourceProvider` for one `AthleteSourceAccount` and owns every
side effect the provider is not allowed to perform:

    provider.import ─▶ raw store ─▶ dedup ─▶ device/capabilities ─▶ persist
                                        │
                                        └─▶ DedupeReview (ambiguous)

Provenance is written as `DataLineage` on both `SourceActivity` and
`Activity`, and `AthleteSourceAccount` is the only place connection state
(cursor, health, timestamps) is updated.
"""

import uuid
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from trailcoach.db.models import (
    Activity,
    ActivityInterval,
    ActivityLink,
    ActivitySourceMetric,
    ActivityStreamChannel,
    ActivityStreamSet,
    ActivityZoneTime,
    AthleteSourceAccount,
    DedupeReview,
    Device,
    MetricCapability,
    SourceActivity,
    WellnessDaily,
    WellnessSourceMetric,
)
from trailcoach.dedup.engine import DedupeAction, DedupeEngine
from trailcoach.ingest.quality import (
    StreamQualityAssessment,
    assess_stream_rows,
    merge_quality_flags,
)
from trailcoach.ingest.raw_store import RawStore
from trailcoach.ingest.streams import write_stream_parquet
from trailcoach.provenance import DataLineage
from trailcoach.sources.provider import (
    ActivityPayload,
    ImportResult,
    SourceProvider,
    WellnessPayload,
)


def add_payload_metrics(
    db: Session, payload: ActivityPayload, sa: SourceActivity, canonical_id: uuid.UUID
) -> tuple[int, int]:
    """Attach the payload's source metrics and zone times to their activity."""
    for metric in payload.metrics:
        metric.activity_id = canonical_id
        metric.source_activity_id = sa.id
        metric.source = sa.source
        db.add(metric)
    for zone in payload.zone_times:
        zone.activity_id = canonical_id
        zone.source_activity_id = sa.id
        zone.source = sa.source
        db.add(zone)
    return len(payload.metrics), len(payload.zone_times)


@dataclass
class IngestSummary:
    source: str
    mode: str
    created: int = 0
    linked: int = 0
    reviewed: int = 0
    reimported: int = 0
    failed: int = 0
    wellness: int = 0
    wellness_metrics: int = 0
    errors: list[str] = field(default_factory=list)
    activity_ids: list[uuid.UUID] = field(default_factory=list)
    review_ids: list[uuid.UUID] = field(default_factory=list)

    @property
    def processed(self) -> int:
        return self.created + self.linked + self.reviewed + self.reimported + self.failed


_WELLNESS_MERGE_SKIP = {
    "quality_flags",
    "provenance",
    "raw_file_id",
    "data_quality",
    "created_at",
    "updated_at",
}


class IngestionOrchestrator:
    def __init__(
        self,
        db: Session,
        raw_store: RawStore | None = None,
        dedupe: DedupeEngine | None = None,
    ) -> None:
        self.db = db
        self.raw_store = raw_store or RawStore()
        self.dedupe = dedupe or DedupeEngine()

    # ------------------------------------------------------------- public

    def run(
        self,
        account: AthleteSourceAccount,
        provider: SourceProvider,
        mode: str = "initial",
        start: date | None = None,
        end: date | None = None,
    ) -> IngestSummary:
        if provider.source != account.source:
            raise ValueError(
                f"provider source {provider.source!r} does not match account {account.source!r}"
            )
        summary = IngestSummary(source=provider.source, mode=mode)
        now = datetime.now(timezone.utc)

        auth = provider.authenticate(account)
        account.auth_status = str(auth.get("auth_status", "unknown"))
        if auth.get("status") != "ok":
            self._mark_failure(account, now)
            summary.errors.append(str(auth.get("error", "authentication failed")))
            self.db.flush()
            return summary

        if mode == "incremental":
            result = provider.incremental_sync(account)
        else:
            result = provider.initial_import(account, start=start, end=end)

        summary.errors.extend(result.errors)
        self._upsert_capabilities(result.capabilities)

        activities = self._pair_activities(result)
        for sa, activity in zip(result.source_activities, activities, strict=True):
            payload = result.payloads.get(sa.source_activity_id)
            savepoint = self.db.begin_nested()
            try:
                self._ingest_activity(account, provider, sa, activity, payload, summary)
                savepoint.commit()
            except Exception as exc:  # noqa: BLE001 - one bad file must not abort the batch
                savepoint.rollback()
                summary.failed += 1
                summary.errors.append(f"{sa.source_activity_id}: {exc}")

        for record in result.wellness_records:
            self._upsert_wellness(account, record)
            summary.wellness += 1

        wellness_days: set[date] = set()
        for wellness_payload in result.wellness_payloads:
            savepoint = self.db.begin_nested()
            try:
                days, n_metrics = self._ingest_wellness_payload(account, wellness_payload)
                savepoint.commit()
            except Exception as exc:  # noqa: BLE001 - un registro malo no aborta el lote
                savepoint.rollback()
                summary.errors.append(f"wellness {wellness_payload.name}: {exc}")
                continue
            wellness_days |= days
            summary.wellness_metrics += n_metrics
        summary.wellness += len(wellness_days)

        if result.cursor:
            account.cursor_json = {**(account.cursor_json or {}), **result.cursor}
        if summary.failed and summary.failed == len(result.source_activities):
            self._mark_failure(account, now)
        else:
            account.health = "ok" if not summary.failed else "degraded"
            account.last_success_at = now
            account.consecutive_failures = 0
        self.db.flush()
        return summary

    # ------------------------------------------------------------ private

    @staticmethod
    def _pair_activities(result: ImportResult) -> list[Activity | None]:
        if len(result.activities) == len(result.source_activities):
            return list(result.activities)
        return [None] * len(result.source_activities)

    def _timezone_flags(self, account: AthleteSourceAccount, activity: Activity) -> list[str]:
        """Marca información de huso horario sin degradar la actividad.

        Un cambio de offset puede ser un viaje real o un cambio de horario de
        verano; por eso es una flag informativa, no una anomalía automática.
        """
        if activity.tz is None:
            return ["timezone_missing"]
        previous = (
            self.db.query(Activity)
            .filter(Activity.athlete_id == account.athlete_id)
            .filter(Activity.start_time_utc < activity.start_time_utc)
            .order_by(Activity.start_time_utc.desc())
            .first()
        )
        if previous is not None and previous.tz and previous.tz != activity.tz:
            return ["timezone_changed"]
        return []

    def _ingest_activity(
        self,
        account: AthleteSourceAccount,
        provider: SourceProvider,
        sa: SourceActivity,
        activity: Activity | None,
        payload: ActivityPayload | None,
        summary: IngestSummary,
    ) -> None:
        sa.athlete_id = account.athlete_id
        sa.account_id = account.id
        if sa.id is None:
            sa.id = uuid.uuid4()

        stream_quality = None
        if payload is not None and payload.stream_rows:
            stream_quality = assess_stream_rows(
                payload.stream_rows, sport=activity.sport if activity else None
            )
            payload.stream_rows = stream_quality.rows
            sa.quality_flags = merge_quality_flags(sa.quality_flags, stream_quality.flags)
            sa.data_quality = stream_quality.data_quality
        if activity is not None:
            activity.athlete_id = account.athlete_id
            if stream_quality is not None:
                activity.quality_flags = merge_quality_flags(
                    activity.quality_flags, stream_quality.flags
                )
                activity.data_quality = stream_quality.data_quality
            timezone_flags = self._timezone_flags(account, activity)
            activity.quality_flags = merge_quality_flags(activity.quality_flags, timezone_flags)
            sa.quality_flags = merge_quality_flags(sa.quality_flags, timezone_flags)

        action = self.dedupe.evaluate(self.db, sa)
        if action.decision == "REIMPORT":
            self._reimport_activity(
                account, provider, sa, activity, payload, action, stream_quality
            )
            summary.reimported += 1
            return
        self.db.add(sa)

        device = self._upsert_device(account, payload.device if payload else None)
        if device is not None:
            sa.device_id = device.id

        raw_file_id = self._store_raw(account, provider, sa, payload)
        if raw_file_id is not None:
            sa.fit_raw_file_id = raw_file_id
            sa.summary_raw_file_id = raw_file_id

        if sa.start_time_utc is None:
            raise ValueError("source activity has no start time")

        lineage = DataLineage(
            source=sa.source,
            timestamp=sa.start_time_utc,
            source_record_id=sa.source_activity_id,
            raw_file_id=raw_file_id,
            device_id=sa.device_id,
            account_id=account.id,
            metric="activity",
            value_type="native",
            confidence=1.0,
            data_quality=sa.data_quality,
        )
        sa.provenance = {**(sa.provenance or {}), **lineage.to_dict()}
        self.db.flush()

        if action.decision == "AUTO_LINK" and action.existing_canonical_activity_id:
            canonical_id = action.existing_canonical_activity_id
            sa.canonical_activity_id = canonical_id
            self._link(sa, canonical_id, "dedupe_auto", action)
            summary.linked += 1
        else:
            if activity is None:
                raise ValueError("provider returned no canonical Activity for source activity")
            activity.athlete_id = account.athlete_id
            activity.provenance = {**(activity.provenance or {}), **lineage.to_dict()}
            if action.decision == "REVIEW":
                activity.quality_flags = [*(activity.quality_flags or []), "dedupe_review_pending"]
            self.db.add(activity)
            self.db.flush()
            canonical_id = activity.id
            sa.canonical_activity_id = canonical_id
            self._link(sa, canonical_id, "primary", action)
            summary.activity_ids.append(canonical_id)
            if action.decision == "REVIEW" and action.review_id:
                self._enrich_review(action)
                summary.review_ids.append(action.review_id)
                summary.reviewed += 1
            else:
                summary.created += 1

        if payload is not None:
            if payload.stream_rows:
                write_stream_parquet(
                    self.db,
                    activity_id=canonical_id,
                    source_activity_id=sa.id,
                    rows=payload.stream_rows,
                    source=sa.source,
                    sha256=(sa.provenance or {}).get("raw_sha256"),
                    version=str((sa.provenance or {}).get("parser_version", "")),
                    gap_summary=stream_quality.gap_summary if stream_quality else None,
                )
            for interval in payload.intervals:
                interval.activity_id = canonical_id
                self.db.add(interval)
            add_payload_metrics(self.db, payload, sa, canonical_id)
        self.db.flush()

    def _reimport_activity(
        self,
        account: AthleteSourceAccount,
        provider: SourceProvider,
        new_sa: SourceActivity,
        activity: Activity | None,
        payload: ActivityPayload | None,
        action: DedupeAction,
        stream_quality: StreamQualityAssessment | None,
    ) -> None:
        """Actualiza lo derivado cuando una fuente reedita una actividad ya vista.

        El RAW antiguo permanece inmutable y content-addressable; el nuevo RAW
        se guarda como otro contenido y la procedencia conserva ambos SHA-256.
        Solo se reemplazan filas normalizadas/derivadas asociadas a esta fuente.
        """
        if action.existing_source_activity_id is None:
            raise ValueError("REIMPORT without existing source activity")
        existing = self.db.get(SourceActivity, action.existing_source_activity_id)
        if existing is None:
            raise ValueError("existing source activity not found for REIMPORT")

        old_provenance = dict(existing.provenance or {})
        new_provenance = dict(new_sa.provenance or {})
        old_sha = old_provenance.get("raw_sha256")
        new_sha = new_provenance.get("raw_sha256")
        old_parser = old_provenance.get("parser_version")
        new_parser = new_provenance.get("parser_version")

        device = self._upsert_device(account, payload.device if payload else None)
        if device is not None:
            existing.device_id = device.id
        raw_file_id = self._store_raw(account, provider, new_sa, payload)
        content_changed = bool(
            (new_sha and old_sha != new_sha)
            or (raw_file_id is not None and raw_file_id != existing.fit_raw_file_id)
        )
        parser_changed = bool(new_parser and old_parser != new_parser)
        if not content_changed and not parser_changed:
            existing.status = "normalized"
            existing.provenance = {
                **old_provenance,
                "last_seen_at": datetime.now(timezone.utc).isoformat(),
            }
            self.db.flush()
            return

        for field_name in (
            "start_time_utc",
            "distance_m",
            "duration_elapsed_s",
            "duration_moving_s",
            "ascent_m",
            "sport_raw",
            "device_name",
            "external_id_raw",
        ):
            setattr(existing, field_name, getattr(new_sa, field_name))
        existing.data_quality = new_sa.data_quality
        existing.quality_flags = list(new_sa.quality_flags or [])
        existing.status = "normalized"
        if raw_file_id is not None:
            existing.fit_raw_file_id = raw_file_id
            existing.summary_raw_file_id = raw_file_id
        existing.provenance = {
            **old_provenance,
            **new_provenance,
            "reimported_at": datetime.now(timezone.utc).isoformat(),
            "previous_raw_sha256": old_sha,
            "reimport_reason": "content_changed" if content_changed else "parser_changed",
        }

        canonical = (
            self.db.get(Activity, existing.canonical_activity_id)
            if existing.canonical_activity_id
            else None
        )
        if canonical is None:
            raise ValueError("REIMPORT source activity has no canonical activity")
        is_primary = canonical.primary_source == existing.source

        # Las métricas/zonas sí tienen `source_activity_id`; se reemplazan solo
        # las de esta fuente. Las vueltas no lo tienen en el esquema actual,
        # así que se regeneran únicamente cuando esta fuente es la primaria.
        self.db.query(ActivitySourceMetric).filter_by(source_activity_id=existing.id).delete(
            synchronize_session=False
        )
        self.db.query(ActivityZoneTime).filter_by(source_activity_id=existing.id).delete(
            synchronize_session=False
        )
        stream_sets = (
            self.db.query(ActivityStreamSet).filter_by(source_activity_id=existing.id).all()
        )
        for stream_set in stream_sets:
            self.db.query(ActivityStreamChannel).filter_by(stream_set_id=stream_set.id).delete(
                synchronize_session=False
            )
            self.db.delete(stream_set)
        if is_primary:
            self.db.query(ActivityInterval).filter_by(activity_id=canonical.id).delete(
                synchronize_session=False
            )
        self.db.flush()

        if is_primary and activity is not None:
            for field_name in (
                "start_time_utc",
                "start_time_local",
                "tz",
                "sport",
                "sub_sport",
                "duration_elapsed_s",
                "duration_moving_s",
                "distance_m",
                "ascent_m",
                "descent_m",
                "avg_hr",
                "max_hr",
                "avg_cadence",
                "avg_power",
            ):
                setattr(canonical, field_name, getattr(activity, field_name))
            canonical.data_quality = activity.data_quality
            canonical.quality_flags = list(activity.quality_flags or [])
            canonical.provenance = {
                **(canonical.provenance or {}),
                **(activity.provenance or {}),
                "last_reimport": {
                    "at": datetime.now(timezone.utc).isoformat(),
                    "source": existing.source,
                    "source_activity_id": existing.source_activity_id,
                    "previous_raw_sha256": old_sha,
                    "raw_sha256": new_sha,
                    "reason": "content_changed" if content_changed else "parser_changed",
                },
            }
        else:
            canonical.quality_flags = merge_quality_flags(
                canonical.quality_flags, ["edited_source_reimported"]
            )

        if payload is not None:
            if payload.stream_rows:
                write_stream_parquet(
                    self.db,
                    activity_id=canonical.id,
                    source_activity_id=existing.id,
                    rows=payload.stream_rows,
                    source=existing.source,
                    sha256=str(new_sha or ""),
                    version=str(new_parser or ""),
                    gap_summary=stream_quality.gap_summary if stream_quality else None,
                )
            if is_primary:
                for interval in payload.intervals:
                    interval.activity_id = canonical.id
                    self.db.add(interval)
            add_payload_metrics(self.db, payload, existing, canonical.id)
        self.db.flush()

    def _link(
        self, sa: SourceActivity, canonical_id: uuid.UUID, method: str, action: DedupeAction
    ) -> None:
        confidence = action.score.final_score if action.score else 1.0
        evidence: dict[str, Any] = {"decision": action.decision, "reason": action.reason}
        if action.score:
            evidence["score"] = asdict(action.score)
        if action.existing_source_activity_id:
            evidence["existing_source_activity_id"] = str(action.existing_source_activity_id)
        self.db.add(
            ActivityLink(
                canonical_activity_id=canonical_id,
                source_activity_id=sa.id,
                match_method=method,
                confidence=confidence,
                evidence=evidence,
            )
        )

    def _enrich_review(self, action: DedupeAction) -> None:
        review = self.db.get(DedupeReview, action.review_id)
        if review is None or action.score is None:
            return
        review.candidates = {
            **(review.candidates or {}),
            "scores": asdict(action.score),
            "existing_canonical_activity_id": (
                str(action.existing_canonical_activity_id)
                if action.existing_canonical_activity_id
                else None
            ),
        }

    def _store_raw(
        self,
        account: AthleteSourceAccount,
        provider: SourceProvider,
        sa: SourceActivity,
        payload: ActivityPayload | None,
    ) -> uuid.UUID | None:
        content = payload.raw_content if payload else None
        kind = payload.raw_kind if payload else "file"
        extension = payload.raw_extension if payload else ""
        content_type = payload.raw_content_type if payload else None
        if content is None:
            content = provider.download_activity_file(account, sa.source_activity_id)
        if content is None:
            return None
        raw = self.raw_store.store(
            self.db,
            content=content,
            source=sa.source,
            kind=kind,
            athlete_id=account.athlete_id,
            source_activity_id=sa.source_activity_id,
            content_type=content_type,
            extension=extension,
            captured_at=sa.start_time_utc,
        )
        raw.parse_status = "ok"
        raw.parser_version = str((sa.provenance or {}).get("parser_version") or "")
        return raw.id

    def _upsert_device(
        self, account: AthleteSourceAccount, info: dict[str, str | None] | None
    ) -> Device | None:
        if not info or not any(info.values()):
            return None
        query = self.db.query(Device).filter_by(
            athlete_id=account.athlete_id,
            serial_number=info.get("serial_number"),
            manufacturer=info.get("manufacturer"),
            model=info.get("model"),
        )
        device = query.first()
        if device is None:
            device = Device(
                athlete_id=account.athlete_id,
                serial_number=info.get("serial_number"),
                manufacturer=info.get("manufacturer"),
                model=info.get("model"),
                name=" ".join(str(p) for p in [info.get("manufacturer"), info.get("model")] if p)
                or None,
            )
            self.db.add(device)
            self.db.flush()
        if account.device_id is None:
            account.device_id = device.id
        return device

    def _upsert_capabilities(self, capabilities: list[MetricCapability]) -> None:
        for cap in capabilities:
            existing = (
                self.db.query(MetricCapability)
                .filter_by(source=cap.source, metric=cap.metric)
                .first()
            )
            if existing is None:
                self.db.add(cap)
            else:
                existing.availability = cap.availability
                existing.confidence_base = cap.confidence_base
                existing.notes = cap.notes
        self.db.flush()

    def _upsert_wellness(
        self,
        account: AthleteSourceAccount,
        record: WellnessDaily,
        raw_file_id: uuid.UUID | None = None,
        raw_name: str | None = None,
    ) -> None:
        """Inserta o completa el día: los campos `None` no borran valores previos."""
        record.athlete_id = account.athlete_id
        record.source = account.source
        record.account_id = account.id
        existing = self.db.get(WellnessDaily, (record.athlete_id, record.date, record.source))
        target = existing if existing is not None else record
        if existing is not None:
            for column in WellnessDaily.__table__.columns:
                if column.primary_key or column.name in _WELLNESS_MERGE_SKIP:
                    continue
                value = getattr(record, column.key)
                if value is not None:
                    setattr(existing, column.key, value)
            existing.quality_flags = list(record.quality_flags or [])
            if record.data_quality:
                existing.data_quality = record.data_quality
        provenance = {**((existing.provenance if existing else None) or {})}
        provenance.update(record.provenance or {})
        if raw_file_id is not None:
            target.raw_file_id = target.raw_file_id or raw_file_id
            if raw_name:
                provenance["raw_file_ids"] = {
                    **provenance.get("raw_file_ids", {}),
                    raw_name: str(raw_file_id),
                }
        target.provenance = provenance
        if existing is None:
            self.db.add(record)
        self.db.flush()

    def _ingest_wellness_payload(
        self, account: AthleteSourceAccount, payload: WellnessPayload
    ) -> tuple[set[date], int]:
        """Guarda el RAW del bienestar y persiste días y métricas enlazados a él."""
        raw_file_id: uuid.UUID | None = None
        if payload.raw_content is not None:
            raw = self.raw_store.store(
                self.db,
                content=payload.raw_content,
                source=account.source,
                kind=payload.raw_kind,
                athlete_id=account.athlete_id,
                content_type=payload.raw_content_type,
                extension=payload.raw_extension,
                captured_at=(
                    datetime.combine(payload.captured_at, datetime.min.time(), timezone.utc)
                    if payload.captured_at
                    else None
                ),
            )
            raw.parse_status = "ok"
            raw_file_id = raw.id
        days: set[date] = set()
        for record in payload.records:
            self._upsert_wellness(account, record, raw_file_id, payload.name)
            days.add(record.date)
        for metric in payload.metrics:
            self._upsert_wellness_metric(account, metric, raw_file_id)
            days.add(metric.date)
        return days, len(payload.metrics)

    def _upsert_wellness_metric(
        self,
        account: AthleteSourceAccount,
        metric: WellnessSourceMetric,
        raw_file_id: uuid.UUID | None,
    ) -> None:
        existing = (
            self.db.query(WellnessSourceMetric)
            .filter_by(
                athlete_id=account.athlete_id,
                date=metric.date,
                source=account.source,
                metric=metric.metric,
            )
            .first()
        )
        target = existing or metric
        if existing is not None:
            existing.value = metric.value
            existing.unit = metric.unit
            existing.value_type = metric.value_type or existing.value_type
            existing.source_field = metric.source_field
        target.athlete_id = account.athlete_id
        target.source = account.source
        target.account_id = account.id
        target.raw_file_id = raw_file_id
        if existing is None:
            self.db.add(metric)
        self.db.flush()

    @staticmethod
    def _mark_failure(account: AthleteSourceAccount, now: datetime) -> None:
        account.health = "error"
        account.last_error_at = now
        account.consecutive_failures = (account.consecutive_failures or 0) + 1
