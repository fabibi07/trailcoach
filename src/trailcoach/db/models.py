import uuid
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from trailcoach.db.base import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Athlete(Base):
    __tablename__ = "athlete"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    display_name: Mapped[str | None] = mapped_column(String(120))
    birth_date: Mapped[date | None] = mapped_column(Date)
    sex: Mapped[str | None] = mapped_column(String(1))
    tz_default: Mapped[str] = mapped_column(String(64), default="UTC")
    units: Mapped[str] = mapped_column(String(16), default="metric")
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    onboarding_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="complete"
    )
    # Consentimiento de ciclo menstrual: None = nunca consultada, "granted" o
    # "revoked". Solo se ingieren datos con "granted"; revocar detiene la
    # captura futura. La fecha permite auditoria.
    menstrual_tracking_consent: Mapped[str | None] = mapped_column(String(16))
    menstrual_consent_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )


class AthleteThreshold(Base):
    __tablename__ = "athlete_threshold"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), nullable=False
    )
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_to: Mapped[date | None] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    value: Mapped[float] = mapped_column(Numeric(12, 6), nullable=False)
    unit: Mapped[str] = mapped_column(String(16), nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="manual")
    confidence: Mapped[float | None] = mapped_column(Numeric(3, 2))
    notes: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (UniqueConstraint("athlete_id", "kind", "valid_from"),)


class ThresholdEstimate(Base):
    """Candidato a umbral del atleta con su origen y evidencia.

    `athlete_threshold` guarda solo el valor efectivo elegido; aquí quedan
    todos los candidatos (derivados de los datos o declarados por el
    dispositivo) para que cada umbral efectivo sea trazable.
    """

    __tablename__ = "threshold_estimate"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    value: Mapped[float] = mapped_column(Numeric(12, 6), nullable=False)
    unit: Mapped[str] = mapped_column(String(16), nullable=False)
    method: Mapped[str] = mapped_column(String(48), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[float | None] = mapped_column(Numeric(3, 2))
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    __table_args__ = (UniqueConstraint("athlete_id", "kind", "valid_from", "method"),)


class AthleteZone(Base):
    __tablename__ = "athlete_zone"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_to: Mapped[date | None] = mapped_column(Date)
    zone_index: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    lower: Mapped[float | None] = mapped_column(Numeric(12, 6))
    upper: Mapped[float | None] = mapped_column(Numeric(12, 6))
    label: Mapped[str | None] = mapped_column(String(64))


class RawFile(Base):
    __tablename__ = "raw_file"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    athlete_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="SET NULL"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    source_activity_id: Mapped[str | None] = mapped_column(String(128), index=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(512), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    content_type: Mapped[str | None] = mapped_column(String(64))
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    parse_status: Mapped[str] = mapped_column(String(16), default="pending")
    parser_version: Mapped[str | None] = mapped_column(String(16))
    parse_error: Mapped[str | None] = mapped_column(Text)


class EventInbox(Base):
    __tablename__ = "event_inbox"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    headers: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    subscription_id: Mapped[str | None] = mapped_column(String(64))
    object_type: Mapped[str | None] = mapped_column(String(32))
    aspect_type: Mapped[str | None] = mapped_column(String(16))
    object_id: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="received")


class Activity(Base):
    __tablename__ = "activity"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), nullable=False
    )
    start_time_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    start_time_local: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tz: Mapped[str | None] = mapped_column(String(64))
    sport: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    sub_sport: Mapped[str | None] = mapped_column(String(32), index=True)
    primary_source: Mapped[str] = mapped_column(String(32), nullable=False)
    data_quality: Mapped[str] = mapped_column(String(16), default="authoritative")
    quality_flags: Mapped[list[str] | None] = mapped_column(JSON, default=list)

    duration_elapsed_s: Mapped[float | None] = mapped_column(Numeric(12, 3))
    duration_moving_s: Mapped[float | None] = mapped_column(Numeric(12, 3))
    distance_m: Mapped[float | None] = mapped_column(Numeric(12, 3))
    ascent_m: Mapped[float | None] = mapped_column(Numeric(12, 3))
    descent_m: Mapped[float | None] = mapped_column(Numeric(12, 3))
    avg_hr: Mapped[float | None] = mapped_column(Numeric(6, 2))
    max_hr: Mapped[float | None] = mapped_column(Numeric(6, 2))
    avg_cadence: Mapped[float | None] = mapped_column(Numeric(6, 2))
    avg_power: Mapped[float | None] = mapped_column(Numeric(8, 2))

    provenance: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict)
    replaced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)

    name: Mapped[str | None] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    is_race: Mapped[bool] = mapped_column(Boolean, default=False)
    rpe: Mapped[int | None] = mapped_column(SmallInteger)
    notes: Mapped[str | None] = mapped_column(Text)


class SourceActivity(Base):
    __tablename__ = "source_activity"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    source_activity_id: Mapped[str] = mapped_column(String(128), nullable=False)
    canonical_activity_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("activity.id", ondelete="SET NULL"), nullable=True
    )
    start_time_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    distance_m: Mapped[float | None] = mapped_column(Numeric(12, 3))
    duration_elapsed_s: Mapped[float | None] = mapped_column(Numeric(12, 3))
    duration_moving_s: Mapped[float | None] = mapped_column(Numeric(12, 3))
    ascent_m: Mapped[float | None] = mapped_column(Numeric(12, 3))
    sport_raw: Mapped[str | None] = mapped_column(String(32))
    device_name: Mapped[str | None] = mapped_column(String(128))
    external_id_raw: Mapped[str | None] = mapped_column(String(128))
    summary_raw_file_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("raw_file.id", ondelete="SET NULL"), nullable=True
    )
    fit_raw_file_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("raw_file.id", ondelete="SET NULL"), nullable=True
    )
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("athlete_source_account.id", ondelete="SET NULL"), nullable=True
    )
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("device.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(16), default="new")
    data_quality: Mapped[str] = mapped_column(String(16), default="degraded")
    quality_flags: Mapped[list[str] | None] = mapped_column(JSON, default=list)
    provenance: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict)

    __table_args__ = (UniqueConstraint("source", "source_activity_id"),)


class ActivityLink(Base):
    __tablename__ = "activity_link"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    canonical_activity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("activity.id", ondelete="CASCADE"), nullable=False
    )
    source_activity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("source_activity.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    match_method: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[float] = mapped_column(Numeric(4, 3), default=0.0)
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    manual_override: Mapped[bool] = mapped_column(Boolean, default=False)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ActivityStreamSet(Base):
    __tablename__ = "activity_stream_set"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    activity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("activity.id", ondelete="CASCADE"), nullable=False
    )
    source_activity_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("source_activity.id", ondelete="SET NULL"), nullable=True
    )
    storage_path: Mapped[str] = mapped_column(String(512), nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False)
    sample_rate_hz: Mapped[float | None] = mapped_column(Numeric(8, 4))
    series_type: Mapped[str] = mapped_column(String(16), default="time")
    channels: Mapped[list[str] | None] = mapped_column(JSON, default=list)
    parser_version: Mapped[str | None] = mapped_column(String(16))
    sha256: Mapped[str | None] = mapped_column(String(64))
    gap_summary: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    __table_args__ = (UniqueConstraint("source_activity_id"),)


class ActivityStreamChannel(Base):
    __tablename__ = "activity_stream_channel"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    stream_set_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("activity_stream_set.id", ondelete="CASCADE"), nullable=False
    )
    channel: Mapped[str] = mapped_column(String(64), nullable=False)
    unit: Mapped[str | None] = mapped_column(String(16))
    n_valid: Mapped[int] = mapped_column(Integer, default=0)
    n_missing: Mapped[int] = mapped_column(Integer, default=0)
    min: Mapped[float | None] = mapped_column(Numeric(16, 6))
    max: Mapped[float | None] = mapped_column(Numeric(16, 6))
    mean: Mapped[float | None] = mapped_column(Numeric(16, 6))
    p50: Mapped[float | None] = mapped_column(Numeric(16, 6))
    p95: Mapped[float | None] = mapped_column(Numeric(16, 6))
    is_derived: Mapped[bool] = mapped_column(Boolean, default=False)
    calc_version: Mapped[str | None] = mapped_column(String(16))

    __table_args__ = (UniqueConstraint("stream_set_id", "channel"),)


class ActivityInterval(Base):
    __tablename__ = "activity_interval"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    activity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("activity.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    start_s: Mapped[float] = mapped_column(Numeric(12, 3), nullable=False)
    end_s: Mapped[float] = mapped_column(Numeric(12, 3), nullable=False)
    start_distance_m: Mapped[float | None] = mapped_column(Numeric(12, 3))
    end_distance_m: Mapped[float | None] = mapped_column(Numeric(12, 3))
    duration_s: Mapped[float | None] = mapped_column(Numeric(12, 3))
    distance_m: Mapped[float | None] = mapped_column(Numeric(12, 3))
    ascent_m: Mapped[float | None] = mapped_column(Numeric(12, 3))
    descent_m: Mapped[float | None] = mapped_column(Numeric(12, 3))
    avg_hr: Mapped[float | None] = mapped_column(Numeric(6, 2))
    max_hr: Mapped[float | None] = mapped_column(Numeric(6, 2))
    avg_speed_mps: Mapped[float | None] = mapped_column(Numeric(10, 4))
    avg_gap_speed_mps: Mapped[float | None] = mapped_column(Numeric(10, 4))
    avg_power_w: Mapped[float | None] = mapped_column(Numeric(8, 2))
    avg_cadence: Mapped[float | None] = mapped_column(Numeric(6, 2))
    avg_grade: Mapped[float | None] = mapped_column(Numeric(8, 4))
    vam_mph: Mapped[float | None] = mapped_column(Numeric(10, 2))
    detector_version: Mapped[str | None] = mapped_column(String(16))
    meta: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class ActivitySourceMetric(Base):
    """Scalar summary metric reported by one source for one activity.

    Metric names are provider-neutral (e.g. `calories_kcal`,
    `aerobic_training_effect`); several sources may report the same metric
    for the same canonical activity, and `SourcePriority` decides which one
    is consumed.
    """

    __tablename__ = "activity_source_metric"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    activity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("activity.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_activity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("source_activity.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[float] = mapped_column(Numeric(14, 4), nullable=False)
    unit: Mapped[str | None] = mapped_column(String(16))
    value_type: Mapped[str] = mapped_column(String(16), default="native")
    source_field: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (UniqueConstraint("source_activity_id", "metric"),)


class ActivityZoneTime(Base):
    """Time spent in one intensity zone, as reported by one source.

    `zone_kind` is a provider-neutral dimension (`heart_rate`, `power`, ...).
    `upper_bound` is the zone's upper limit as configured on the source at
    the time of the activity, which may differ from `AthleteZone`.
    """

    __tablename__ = "activity_zone_time"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    activity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("activity.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_activity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("source_activity.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    zone_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    zone_index: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    seconds: Mapped[float] = mapped_column(Numeric(12, 3), nullable=False)
    upper_bound: Mapped[float | None] = mapped_column(Numeric(10, 3))
    unit: Mapped[str | None] = mapped_column(String(16))
    calc_basis: Mapped[str | None] = mapped_column(String(32))

    __table_args__ = (UniqueConstraint("source_activity_id", "zone_kind", "zone_index"),)


class ActivityFeature(Base):
    __tablename__ = "activity_feature"

    activity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("activity.id", ondelete="CASCADE"), primary_key=True
    )
    feature_set_version: Mapped[str] = mapped_column(String(16), primary_key=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    inputs_hash: Mapped[str | None] = mapped_column(String(64))

    gap_avg_speed_mps: Mapped[float | None] = mapped_column(Numeric(10, 6))
    ngp_mps: Mapped[float | None] = mapped_column(Numeric(10, 6))
    intensity_factor: Mapped[float | None] = mapped_column(Numeric(6, 4))
    ascent_m: Mapped[float | None] = mapped_column(Numeric(12, 3))
    descent_m: Mapped[float | None] = mapped_column(Numeric(12, 3))
    vertical_work_j_per_kg: Mapped[float | None] = mapped_column(Numeric(12, 3))
    climbing_rate_mph: Mapped[float | None] = mapped_column(Numeric(10, 2))
    descent_rate_mph: Mapped[float | None] = mapped_column(Numeric(10, 2))
    technical_descent_pct: Mapped[float | None] = mapped_column(Numeric(6, 3))
    hr_drift_pct: Mapped[float | None] = mapped_column(Numeric(6, 3))
    decoupling_pct: Mapped[float | None] = mapped_column(Numeric(6, 3))
    efficiency_index: Mapped[float | None] = mapped_column(Numeric(8, 4))
    time_in_hr_zone: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    time_in_pace_zone: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    time_in_grade_bin: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    best_efforts: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    mean_max_curve_path: Mapped[str | None] = mapped_column(String(512))
    running_dynamics: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    extra: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class ActivityLoad(Base):
    __tablename__ = "activity_load"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    activity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("activity.id", ondelete="CASCADE"), nullable=False
    )
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    value: Mapped[float] = mapped_column(Numeric(12, 3), nullable=False)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    selection_reason: Mapped[str | None] = mapped_column(String(255))
    threshold_refs: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    model_version: Mapped[str] = mapped_column(String(16), nullable=False)
    inputs_hash: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (UniqueConstraint("activity_id", "method", "model_version"),)


class DailyLoad(Base):
    __tablename__ = "daily_load"

    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), primary_key=True
    )
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    load_primary: Mapped[float | None] = mapped_column(Numeric(12, 3))
    load_by_method: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    duration_s: Mapped[float | None] = mapped_column(Numeric(12, 3))
    distance_m: Mapped[float | None] = mapped_column(Numeric(12, 3))
    ascent_m: Mapped[float | None] = mapped_column(Numeric(12, 3))
    descent_m: Mapped[float | None] = mapped_column(Numeric(12, 3))
    vertical_work_j_per_kg: Mapped[float | None] = mapped_column(Numeric(12, 3))
    n_activities: Mapped[int] = mapped_column(Integer, default=0)
    has_degraded: Mapped[bool] = mapped_column(Boolean, default=False)


class TrainingMetricDaily(Base):
    __tablename__ = "training_metric_daily"

    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), primary_key=True
    )
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    ctl: Mapped[float | None] = mapped_column(Numeric(10, 3))
    atl: Mapped[float | None] = mapped_column(Numeric(10, 3))
    tsb: Mapped[float | None] = mapped_column(Numeric(10, 3))
    ramp_rate_7d: Mapped[float | None] = mapped_column(Numeric(8, 4))
    monotony_7d: Mapped[float | None] = mapped_column(Numeric(8, 4))
    strain_7d: Mapped[float | None] = mapped_column(Numeric(10, 3))
    ctl_ascent: Mapped[float | None] = mapped_column(Numeric(10, 3))
    atl_ascent: Mapped[float | None] = mapped_column(Numeric(10, 3))
    model_version: Mapped[str] = mapped_column(String(16), nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    is_stale: Mapped[bool] = mapped_column(Boolean, default=False)


class WellnessDaily(Base):
    __tablename__ = "wellness_daily"

    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), primary_key=True
    )
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    source: Mapped[str] = mapped_column(String(32), primary_key=True, default="unknown")
    resting_hr: Mapped[float | None] = mapped_column(Numeric(6, 2))
    hrv_status: Mapped[str | None] = mapped_column(String(16))
    hrv_ms: Mapped[float | None] = mapped_column(Numeric(8, 4))
    body_battery_min: Mapped[int | None] = mapped_column(SmallInteger)
    body_battery_max: Mapped[int | None] = mapped_column(SmallInteger)
    sleep_score: Mapped[int | None] = mapped_column(SmallInteger)
    sleep_duration_s: Mapped[float | None] = mapped_column(Numeric(10, 3))
    training_readiness: Mapped[int | None] = mapped_column(SmallInteger)
    vo2max: Mapped[float | None] = mapped_column(Numeric(6, 2))
    weight_kg: Mapped[float | None] = mapped_column(Numeric(6, 3))
    data_quality: Mapped[str] = mapped_column(String(16), default="authoritative")
    quality_flags: Mapped[list[str] | None] = mapped_column(JSON, default=list)
    provenance: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict)
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("athlete_source_account.id", ondelete="SET NULL"), nullable=True
    )
    raw_file_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("raw_file.id", ondelete="SET NULL"), nullable=True
    )


class WellnessSourceMetric(Base):
    """Métrica diaria de bienestar reportada por una fuente.

    Complementa a `WellnessDaily` con métricas que no tienen columna propia
    (pasos, estrés, etapas de sueño, ...). Los nombres son neutrales respecto
    de la fuente; `SourcePriority` decide qué fuente se consume.
    """

    __tablename__ = "wellness_source_metric"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), nullable=False, index=True
    )
    date: Mapped[date] = mapped_column(Date, nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[float] = mapped_column(Numeric(14, 4), nullable=False)
    unit: Mapped[str | None] = mapped_column(String(16))
    value_type: Mapped[str] = mapped_column(String(16), default="native")
    source_field: Mapped[str | None] = mapped_column(String(64))
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("athlete_source_account.id", ondelete="SET NULL"), nullable=True
    )
    raw_file_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("raw_file.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (UniqueConstraint("athlete_id", "date", "source", "metric"),)


class AthleteStateSnapshot(Base):
    __tablename__ = "athlete_state_snapshot"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), nullable=False
    )
    as_of: Mapped[date] = mapped_column(Date, nullable=False)
    state_version: Mapped[str] = mapped_column(String(16), nullable=False)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    quality: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("athlete_id", "as_of", "state_version"),)


class Job(Base):
    __tablename__ = "job"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    dedupe_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    priority: Mapped[int] = mapped_column(SmallInteger, default=0)
    status: Mapped[str] = mapped_column(String(16), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[str | None] = mapped_column(String(64))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SourceState(Base):
    """DEPRECATED per-athlete source state kept for backward compatibility.

    The canonical source state for new code is `AthleteSourceAccount`.
    This table is now keyed by `(athlete_id, source)` so multiple athletes
    can share a source slug without collision.

    Removal plan: once all existing consumers migrate to `AthleteSourceAccount`,
    drop this table and delete this class. No new code should reference it.
    """

    __tablename__ = "source_state"

    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), primary_key=True
    )
    source: Mapped[str] = mapped_column(String(32), primary_key=True)
    health: Mapped[str] = mapped_column(String(16), default="unknown")
    auth_status: Mapped[str] = mapped_column(String(32), default="unknown")
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    cursor: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class CalcVersionRegistry(Base):
    __tablename__ = "calc_version_registry"

    stage: Mapped[str] = mapped_column(String(32), primary_key=True)
    version: Mapped[str] = mapped_column(String(16), nullable=False)
    activated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    notes: Mapped[str | None] = mapped_column(Text)


class DedupeReview(Base):
    __tablename__ = "dedupe_review"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source_activity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("source_activity.id", ondelete="CASCADE"), nullable=False
    )
    candidates: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    final_score: Mapped[float | None] = mapped_column(Numeric(4, 3))
    reason: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    resolved_by: Mapped[str | None] = mapped_column(String(64))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Platform(Base):
    __tablename__ = "platform"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_aggregator: Mapped[bool] = mapped_column(Boolean, default=False)
    kind: Mapped[str | None] = mapped_column(String(32))


class Device(Base):
    __tablename__ = "device"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), nullable=False, index=True
    )
    serial_number: Mapped[str | None] = mapped_column(String(64), index=True)
    manufacturer: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str | None] = mapped_column(String(120))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("athlete_id", "serial_number", "manufacturer", "model"),)


class AthleteSourceAccount(Base):
    __tablename__ = "athlete_source_account"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    platform_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("platform.id", ondelete="SET NULL"), nullable=True
    )
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("device.id", ondelete="SET NULL"), nullable=True
    )
    display_name: Mapped[str | None] = mapped_column(String(120))
    auth_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    cursor_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict)
    health: Mapped[str] = mapped_column(String(16), default="unknown")
    auth_status: Mapped[str] = mapped_column(String(32), default="unknown")
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)

    athlete: Mapped["Athlete"] = relationship()

    __table_args__ = (UniqueConstraint("athlete_id", "source"),)


class MetricCapability(Base):
    __tablename__ = "metric_capability"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    availability: Mapped[str] = mapped_column(String(16), default="unavailable")
    confidence_base: Mapped[float | None] = mapped_column(Numeric(3, 2))
    notes: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (UniqueConstraint("source", "metric"),)


class SourcePriority(Base):
    __tablename__ = "source_priority"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), nullable=False, index=True
    )
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    priority: Mapped[list[str]] = mapped_column(JSON, default=list)

    __table_args__ = (UniqueConstraint("athlete_id", "metric"),)


class RaceGoal(Base):
    """Carrera objetivo del atleta (una activa a la vez: la próxima por fecha)."""

    __tablename__ = "race_goal"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    race_date: Mapped[date] = mapped_column(Date, nullable=False)
    distance_km: Mapped[float] = mapped_column(Numeric(8, 2), nullable=False)
    ascent_m: Mapped[float | None] = mapped_column(Numeric(8, 1))
    target_time_h: Mapped[float | None] = mapped_column(Numeric(6, 2))
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="trail")


class Injury(Base):
    """Lesión o molestia reportada por el atleta (autoreportada, no detectada).

    `end_date` nulo = molestia activa. El sistema no diagnostica: solo
    registra lo que el atleta declara y lo usa para contextualizar avisos.
    """

    __tablename__ = "injury"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), nullable=False, index=True
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date)
    zone: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="molestia")
    severity: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    notes: Mapped[str | None] = mapped_column(String(500))

class User(Base):
    """Usuario de la plataforma (login Google OIDC).

    `google_sub` es el identificador estable que Google entrega en el claim
    `sub`; no cambia aunque el usuario cambie su correo visible. Roles:
    athlete / coach / admin. Estados: invited / active / suspended.
    """

    __tablename__ = "user"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    display_name: Mapped[str | None] = mapped_column(String(120))
    picture_url: Mapped[str | None] = mapped_column(String(500))
    google_sub: Mapped[str | None] = mapped_column(String(64), unique=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="athlete")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="invited")
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CoachAthleteAccess(Base):
    """Asignación de un atleta a un entrenador con su nivel de acceso."""

    __tablename__ = "coach_athlete_access"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    coach_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), nullable=False, index=True
    )
    access_level: Mapped[str] = mapped_column(String(16), nullable=False, default="read")

    __table_args__ = (UniqueConstraint("coach_user_id", "athlete_id"),)


class SyncJob(Base):
    """Trabajo de sincronización en la cola central multiusuario.

    `error_safe_message` nunca contiene secretos: solo texto apto para
    mostrar al admin/entrenador. `stats_json` guarda conteos del resultado
    (actividades nuevas, días de bienestar, etc.).
    """

    __tablename__ = "sync_job"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    athlete_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("athlete.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="daily")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_safe_message: Mapped[str | None] = mapped_column(Text)
    stats_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
