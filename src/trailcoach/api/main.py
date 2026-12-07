"""FastAPI application."""

from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, cast
from uuid import UUID

import polars as pl
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func
from sqlalchemy.orm import Session

from trailcoach.api.context import athlete_id_ctx, resolve_athlete
from trailcoach.api.views import router as views_router
from trailcoach.core.config import settings
from trailcoach.db.models import (
    Activity,
    ActivityInterval,
    ActivityStreamChannel,
    ActivityStreamSet,
    Athlete,
    AthleteSourceAccount,
    AthleteThreshold,
    DailyLoad,
    DedupeReview,
    Injury,
    SourceActivity,
    TrainingMetricDaily,
)
from trailcoach.db.session import SessionLocal, get_db
from trailcoach.training.engine import activity_day
from trailcoach.training.insights import (
    build_insights,
    injury_insight,
    sort_insights,
    stale_threshold_insight,
)
from trailcoach.training.recovery import recovery_insights, wellness_series
from trailcoach.training.thresholds import get_thresholds, stale_thresholds


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


app = FastAPI(title="TrailCoach", version="0.1.0", lifespan=lifespan)
app.include_router(views_router)

# Modo solo-lectura (compartir dashboard): bloquea escrituras en la API.
# El Coach IA (POST /v1/ask) sigue permitido: no modifica datos del atleta.
_READ_ONLY_ALLOWED = {("POST", "/v1/ask")}


@app.middleware("http")
async def athlete_context_middleware(request, call_next):
    """Deja el athlete_id de la query en una contextvar para todo el request."""
    token = None
    raw = request.query_params.get("athlete_id")
    if raw:
        try:
            token = athlete_id_ctx.set(UUID(raw))
        except (ValueError, AttributeError):
            token = athlete_id_ctx.set(None)
    try:
        return await call_next(request)
    finally:
        if token is not None:
            athlete_id_ctx.reset(token)


@app.middleware("http")
async def read_only_guard(request, call_next):
    if (
        settings.read_only
        and request.method not in ("GET", "HEAD", "OPTIONS")
        and (request.method, request.url.path) not in _READ_ONLY_ALLOWED
    ):
        return JSONResponse(
            {"detail": "Instancia en modo solo-lectura (compartida)"},
            status_code=403,
        )
    return await call_next(request)

FRONTEND_DIR = Path(__file__).parent.parent.parent.parent / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


@app.get("/")
def index():
    if FRONTEND_DIR.exists():
        return FileResponse(FRONTEND_DIR / "index.html")
    return {"message": "TrailCoach API is running"}


def _get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


DbSession = Annotated[Session, Depends(_get_db)]


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/v1/athletes")
def list_athletes(db: DbSession):
    """Lista de atletas para el selector (sin datos sensibles)."""
    return [
        {"id": str(a.id), "display_name": a.display_name, "sex": a.sex}
        for a in db.query(Athlete).order_by(Athlete.created_at).all()
    ]


@app.get("/v1/athlete")
def get_athlete(db: DbSession):
    athlete = resolve_athlete(db)
    if not athlete:
        raise HTTPException(404, "No athlete configured")
    return {
        "id": str(athlete.id),
        "display_name": athlete.display_name,
        "sex": athlete.sex,
        "tz_default": athlete.tz_default,
        "units": athlete.units,
    }


@app.get("/v1/activities")
def list_activities(
    db: DbSession,
    from_date: date | None = None,
    to_date: date | None = None,
    limit: int = 50,
    offset: int = 0,
    sport: str | None = None,
):
    athlete = resolve_athlete(db)
    q = db.query(Activity).filter(Activity.athlete_id == athlete.id)
    if sport:
        q = q.filter(Activity.sport == sport)
    if from_date:
        q = q.filter(activity_day() >= from_date)
    if to_date:
        q = q.filter(activity_day() <= to_date)
    q = q.order_by(Activity.start_time_utc.desc()).offset(offset).limit(min(limit, 200))
    return [
        {
            "id": str(a.id),
            "start_time_utc": a.start_time_utc.isoformat() if a.start_time_utc else None,
            "sport": a.sport,
            "distance_km": round(a.distance_m / 1000, 3) if a.distance_m else None,
            "duration_min": round(a.duration_elapsed_s / 60, 2) if a.duration_elapsed_s else None,
            "ascent_m": a.ascent_m,
            "data_quality": a.data_quality,
            "name": a.name,
        }
        for a in q.all()
    ]


@app.get("/v1/sports")
def list_sports(db: DbSession):
    """Deportes distintos presentes en las actividades del atleta (para filtros de UI)."""
    athlete = resolve_athlete(db)
    rows = (
        db.query(Activity.sport)
        .filter(Activity.athlete_id == athlete.id)
        .distinct()
        .all()
    )
    return sorted(r[0] for r in rows if r[0])


@app.get("/v1/dedupe/reviews")
def list_dedupe_reviews(db: DbSession, status: str = "pending", limit: int = 50):
    """Lista revisiones de deduplicación sin exponer contenido RAW."""
    rows = (
        db.query(DedupeReview, SourceActivity)
        .join(SourceActivity, SourceActivity.id == DedupeReview.source_activity_id)
        .filter(DedupeReview.status == status)
        .order_by(SourceActivity.start_time_utc.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "id": str(review.id),
            "status": review.status,
            "reason": review.reason,
            "final_score": review.final_score,
            "candidates": review.candidates,
            "source_activity": {
                "id": str(sa.id),
                "source": sa.source,
                "source_activity_id": sa.source_activity_id,
                "start_time_utc": sa.start_time_utc.isoformat() if sa.start_time_utc else None,
                "distance_km": round(float(sa.distance_m) / 1000, 3) if sa.distance_m else None,
                "duration_min": (
                    round(float(sa.duration_elapsed_s) / 60, 2) if sa.duration_elapsed_s else None
                ),
                "device": sa.device_name,
            },
        }
        for review, sa in rows
    ]


@app.get("/v1/activities/{activity_id}")
def get_activity(activity_id: UUID, db: DbSession):
    a = db.query(Activity).filter(Activity.id == activity_id).first()
    if not a:
        raise HTTPException(404, "Activity not found")
    sources = (
        db.query(SourceActivity).filter(SourceActivity.canonical_activity_id == activity_id).all()
    )
    intervals = (
        db.query(ActivityInterval)
        .filter(ActivityInterval.activity_id == activity_id)
        .order_by(ActivityInterval.seq)
        .all()
    )
    stream_set = (
        db.query(ActivityStreamSet).filter(ActivityStreamSet.activity_id == activity_id).first()
    )
    channels = []
    if stream_set:
        channels = (
            db.query(ActivityStreamChannel)
            .filter(ActivityStreamChannel.stream_set_id == stream_set.id)
            .all()
        )
    return {
        "id": str(a.id),
        "start_time_utc": a.start_time_utc.isoformat() if a.start_time_utc else None,
        "sport": a.sport,
        "distance_km": round(a.distance_m / 1000, 3) if a.distance_m else None,
        "duration_min": round(a.duration_elapsed_s / 60, 2) if a.duration_elapsed_s else None,
        "ascent_m": a.ascent_m,
        "descent_m": a.descent_m,
        "avg_hr": a.avg_hr,
        "max_hr": a.max_hr,
        "avg_power": a.avg_power,
        "avg_cadence": a.avg_cadence,
        "data_quality": a.data_quality,
        "quality_flags": a.quality_flags,
        "sources": [
            {
                "source": s.source,
                "source_id": s.source_activity_id,
                "device": s.device_name,
                "data_quality": s.data_quality,
                "quality_flags": s.quality_flags,
            }
            for s in sources
        ],
        "intervals": [
            {
                "kind": i.kind,
                "seq": i.seq,
                "duration_min": round(i.duration_s / 60, 2) if i.duration_s else None,
                "distance_km": round(i.distance_m / 1000, 3) if i.distance_m else None,
                "ascent_m": i.ascent_m,
                "avg_hr": i.avg_hr,
                "avg_speed_kmh": round(i.avg_speed_mps * 3.6, 2) if i.avg_speed_mps else None,
            }
            for i in intervals
        ],
        "streams": {
            "path": stream_set.storage_path if stream_set else None,
            "sample_count": stream_set.sample_count if stream_set else None,
            "gap_summary": stream_set.gap_summary if stream_set else None,
            "channels": [
                {"channel": c.channel, "unit": c.unit, "min": c.min, "max": c.max, "mean": c.mean}
                for c in channels
            ],
        },
    }


def _pace_min_km(s: pl.Series) -> pl.Series:
    """Convert speed (m/s) to pace (min/km), capping very slow/stopped samples."""

    def _to_pace(v: float | None) -> float | None:
        if v is None or v <= 0:
            return None
        pace = 16.6666667 / v
        return None if pace > 20 else pace

    return cast(pl.Series, s.map_elements(_to_pace, return_dtype=pl.Float64))


@app.get("/v1/activities/{activity_id}/timeseries")
def get_timeseries(
    activity_id: UUID,
    db: DbSession,
    channels: str | None = None,
    max_points: int = Query(default=2000, ge=10, le=20000),
):
    """Return downsampled timeseries for an activity, with derived running channels."""
    from trailcoach.core.config import settings
    from trailcoach.training.grade import add_grade_to_dataframe, grade_adjusted_speed

    stream_set = (
        db.query(ActivityStreamSet).filter(ActivityStreamSet.activity_id == activity_id).first()
    )
    if not stream_set:
        raise HTTPException(404, "No stream data")
    path = settings.processed_root_path / stream_set.storage_path
    if not path.exists():
        raise HTTPException(404, "Parquet file missing")
    df = pl.read_parquet(path)

    # Derive grade and grade-adjusted speed/pace on demand.
    df = add_grade_to_dataframe(df)
    if "speed_mps" in df.columns:
        gap = [
            grade_adjusted_speed(s, g)
            for s, g in zip(df["speed_mps"].to_list(), df["grade_pct"].to_list(), strict=False)
        ]
        df = df.with_columns(
            pl.Series("gap_mps", gap, dtype=pl.Float64),
            _pace_min_km(df["speed_mps"]).alias("pace_min_km"),
        )
        if "gap_mps" in df.columns:
            df = df.with_columns(_pace_min_km(df["gap_mps"]).alias("gap_pace_min_km"))

    available = [c for c in df.columns if c != "t_s"]

    requested = (channels or "").split(",")
    requested = [c.strip() for c in requested if c.strip()]
    if not requested:
        requested = ["altitude_m", "hr_bpm", "speed_mps", "grade_pct", "pace_min_km"]
    requested = [c for c in requested if c in df.columns]
    if not requested:
        requested = available[:5]

    if len(df) > max_points:
        step = max(1, len(df) // max_points)
        df = df[::step]

    return {
        "activity_id": str(activity_id),
        "channels": requested,
        "available": available,
        "count": len(df),
        "data": {c: df[c].to_list() for c in ["t_s"] + requested if c in df.columns},
    }


@app.get("/v1/weekly-volume")
def weekly_volume(db: DbSession, weeks: int = 12, group_by: str = "week", sport: str | None = None):
    """Aggregated weekly volume for charts."""
    today = date.today()
    start = datetime.combine(today - timedelta(weeks=weeks), datetime.min.time())
    q = db.query(Activity).filter(
        Activity.athlete_id == resolve_athlete(db).id,
        Activity.start_time_utc >= start,
    )
    if sport:
        q = q.filter(Activity.sport == sport)
    activities = q.order_by(Activity.start_time_utc).all()
    from collections import defaultdict
    from typing import Any

    weeks_agg: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"duration_s": 0.0, "distance_m": 0.0, "ascent_m": 0.0, "n": 0}
    )
    for a in activities:
        if a.start_time_utc is None:
            continue
        if group_by == "month":
            key = a.start_time_utc.strftime("%Y-%m")
        else:
            # ISO calendar week: YYYY-WNN
            y, w, _ = a.start_time_utc.isocalendar()
            key = f"{y}-W{w:02d}"
        weeks_agg[key]["duration_s"] += float(a.duration_elapsed_s) if a.duration_elapsed_s else 0
        weeks_agg[key]["distance_m"] += float(a.distance_m) if a.distance_m else 0
        weeks_agg[key]["ascent_m"] += float(a.ascent_m) if a.ascent_m else 0
        weeks_agg[key]["n"] += 1
    return [
        {
            "week": key,
            "period": key,
            "duration_h": round(v["duration_s"] / 3600, 2),
            "distance_km": round(v["distance_m"] / 1000, 2),
            "ascent_m": v["ascent_m"],
            "activities": v["n"],
        }
        for key, v in sorted(weeks_agg.items())
    ]


@app.get("/v1/pmc")
def get_pmc(
    db: DbSession,
    from_date: date | None = None,
    to_date: date | None = None,
):
    """Performance Management Chart data (CTL/ATL/TSB)."""
    q = db.query(TrainingMetricDaily).filter(
        TrainingMetricDaily.athlete_id == resolve_athlete(db).id
    ).order_by(TrainingMetricDaily.date)
    if from_date:
        q = q.filter(TrainingMetricDaily.date >= from_date)
    if to_date:
        q = q.filter(TrainingMetricDaily.date <= to_date)
    rows = q.all()
    return [
        {
            "date": r.date.isoformat(),
            "ctl": r.ctl,
            "atl": r.atl,
            "tsb": r.tsb,
            "ctl_ascent": r.ctl_ascent,
            "atl_ascent": r.atl_ascent,
            "is_stale": r.is_stale,
        }
        for r in rows
    ]


def _tsb_label(tsb: float | None) -> str:
    if tsb is None:
        return "unknown"
    if tsb > 25:
        return "very high"
    if tsb > 10:
        return "high"
    if tsb < -30:
        return "very low"
    if tsb < -10:
        return "low"
    return "neutral"


@app.get("/v1/athlete-state")
def athlete_state():
    """Summarised athlete state for the AI Coach."""
    with get_db() as db:
        athlete = resolve_athlete(db)
        if athlete is None:
            raise HTTPException(404, "No athlete configured")
        return athlete_state_data(db, athlete)


CYCLE_PHASE_ES = {1: "menstrual", 2: "folicular", 3: "ovulatoria", 4: "lutea"}


def menstrual_cycle_state(db, athlete: Athlete, today: date) -> dict | None:
    """Estado del ciclo menstrual proyectado a hoy desde el ultimo snapshot.

    El sync guarda el resumen en cursor_json["menstrual_cycle"] (opt-in).
    Como el sync es diario, la proyeccion lineal solo cubre dias sin sync.
    """
    account = (
        db.query(AthleteSourceAccount)
        .filter(
            AthleteSourceAccount.athlete_id == athlete.id,
            AthleteSourceAccount.source == "garmin_connect",
        )
        .first()
    )
    if account is None:
        return None
    stored = (account.cursor_json or {}).get("menstrual_cycle") or {}
    summary = stored.get("summary")
    fetched = stored.get("fetched_at")
    if not summary or not fetched:
        return None
    try:
        fetched_date = date.fromisoformat(str(fetched)[:10])
    except ValueError:
        return None
    drift = max(0, (today - fetched_date).days)
    phase = summary.get("currentPhase")
    day_in_cycle = (summary.get("dayInCycle") or 0) + drift
    days_next = summary.get("daysUntilNextPhase")
    if days_next is not None:
        days_next = max(0, days_next - drift)
    return {
        "phase": CYCLE_PHASE_ES.get(phase, f"fase {phase}"),
        "day_in_cycle": day_in_cycle,
        "days_until_next_phase": days_next,
        "period_length_d": summary.get("periodLength"),
        "predicted_cycle_length_d": summary.get("predictedCycleLength"),
        "as_of": fetched_date.isoformat(),
    }


def athlete_state_data(db, athlete: Athlete) -> dict:
    """Estado del atleta calculado (base del dashboard y del Coach IA)."""
    today = date.today()
    # ventanas inclusivas: "últimos 7 días" = hoy y los 6 anteriores (7 fechas)
    week_start = today - timedelta(days=6)
    month_start = today - timedelta(days=27)

    pmc = (
        db.query(TrainingMetricDaily)
        .filter(
            TrainingMetricDaily.athlete_id == athlete.id,
            TrainingMetricDaily.date <= today,
        )
        .order_by(TrainingMetricDaily.date.desc())
        .first()
    )

    def _aggregate(start: date):
        rows = (
            db.query(DailyLoad)
            .filter(
                DailyLoad.athlete_id == athlete.id,
                DailyLoad.date >= start,
                DailyLoad.date <= today,
            )
            .all()
        )
        return {
            "load": round(sum(float(r.load_primary or 0) for r in rows), 2),
            "duration_h": round(sum(float(r.duration_s or 0) for r in rows) / 3600, 2),
            "distance_km": round(sum(float(r.distance_m or 0) for r in rows) / 1000, 2),
            "ascent_m": round(sum(float(r.ascent_m or 0) for r in rows), 2),
            "n_activities": sum(r.n_activities for r in rows),
        }

    thresholds = get_thresholds(db, athlete.id, today)
    last_7d = _aggregate(week_start)
    last_28d = _aggregate(month_start)

    best_pace = (
        db.query(func.max(AthleteThreshold.value))
        .filter(
            AthleteThreshold.athlete_id == athlete.id,
            AthleteThreshold.kind == "ftp_pace_mps",
            AthleteThreshold.valid_from >= today - timedelta(days=365),
            AthleteThreshold.valid_from <= today,
        )
        .scalar()
    )
    last_activity = (
        db.query(func.max(DailyLoad.date))
        .filter(
            DailyLoad.athlete_id == athlete.id,
            DailyLoad.n_activities > 0,
            DailyLoad.date <= today,
        )
        .scalar()
    )
    pace = thresholds.get("ftp_pace_mps")
    insights = build_insights(
        today=today,
        tsb=float(pmc.tsb) if pmc and pmc.tsb is not None else None,
        ramp_rate_7d=(float(pmc.ramp_rate_7d) if pmc and pmc.ramp_rate_7d is not None else None),
        load_7d=last_7d["load"],
        load_28d=last_28d["load"],
        ftp_pace_mps=float(pace.value) if pace else None,
        ftp_pace_best_365d_mps=float(best_pace) if best_pace is not None else None,
        ftp_pace_source=pace.source if pace else None,
        last_activity=last_activity,
    )
    wellness = wellness_series(db, athlete.id, 31, today)
    rec = recovery_insights(wellness, today)
    stale_insights = []
    for stale in stale_thresholds(db, athlete.id, today):
        insight = stale_threshold_insight(stale)
        if insight is not None:
            stale_insights.append(asdict(insight))

    # Estado del atleta P4: ACWR, monotonía/strain y readiness.
    from trailcoach.training.state import acwr, acwr_zone, foster, readiness

    daily_rows = (
        db.query(DailyLoad)
        .filter(
            DailyLoad.athlete_id == athlete.id,
            DailyLoad.date >= week_start,
            DailyLoad.date <= today,
        )
        .all()
    )
    by_day = {r.date: float(r.load_primary or 0) for r in daily_rows}
    daily_loads = [by_day.get(today - timedelta(days=i), 0.0) for i in range(6, -1, -1)]
    acwr_value = acwr(last_7d["load"], last_28d["load"])
    zone = acwr_zone(acwr_value)
    foster_metrics = foster(daily_loads)
    last_w = wellness[-1] if wellness else {}
    ready = readiness(
        hrv_ms=last_w.get("hrv_ms"),
        hrv_low=last_w.get("hrv_baseline_low_ms"),
        hrv_high=last_w.get("hrv_baseline_high_ms"),
        sleep_h=last_w.get("sleep_h"),
        tsb=float(pmc.tsb) if pmc and pmc.tsb is not None else None,
    )

    health_insights: list[dict] = []
    if foster_metrics["strain"] is not None and foster_metrics["strain"] > 5000:
        health_insights.append(
            {
                "kind": "strain",
                "level": "warn",
                "title": "Semana monótona y densa",
                "message": (
                    f"Strain de Foster {foster_metrics['strain']:.0f} (monotonía "
                    f"{foster_metrics['monotony']}): varios días seguidos de carga parecida "
                    "sin días livianos. Alternar días duros y suaves reduce riesgo."
                ),
            }
        )
    active_injuries = (
        db.query(Injury)
        .filter(Injury.athlete_id == athlete.id, Injury.end_date.is_(None))
        .order_by(Injury.severity.desc())
        .all()
    )
    injuries_payload = [
        {
            "id": str(i.id),
            "start_date": i.start_date.isoformat(),
            "zone": i.zone,
            "kind": i.kind,
            "severity": i.severity,
            "notes": i.notes,
            "days_active": (today - i.start_date).days,
        }
        for i in active_injuries
    ]
    inj_insight = injury_insight(injuries_payload, today)
    if inj_insight is not None:
        health_insights.append(asdict(inj_insight))
    insights = sort_insights(
        [*(asdict(i) for i in rec), *insights, *stale_insights, *health_insights]
    )

    return {
        "as_of": today.isoformat(),
        "athlete": {
            "id": str(athlete.id),
            "display_name": athlete.display_name,
            "sex": athlete.sex,
        },
        "cycle": menstrual_cycle_state(db, athlete, today),
        "fitness": {"ctl": pmc.ctl, "label": "fitness"} if pmc else None,
        "fatigue": {"atl": pmc.atl, "label": "fatigue"} if pmc else None,
        "form": {
            "tsb": pmc.tsb,
            "label": _tsb_label(pmc.tsb),
        }
        if pmc
        else None,
        "ramp_rate_7d": pmc.ramp_rate_7d if pmc else None,
        "acwr": {"value": acwr_value, "zone": zone},
        "foster": foster_metrics,
        "readiness": ready,
        "last_7d": last_7d,
        "last_28d": last_28d,
        "injuries": injuries_payload,
        "insights": insights,
        "thresholds_active": {
            kind: {
                "value": float(t.value),
                "unit": t.unit,
                "valid_from": t.valid_from.isoformat(),
                "source": t.source,
            }
            for kind, t in thresholds.items()
        },
    }


@app.get("/v1/hr-zones")
def get_hr_zones(db: DbSession):
    """Zonas de pulso configuradas en el reloj del atleta (por deporte).

    Fuente: /biometric-service/heartRateZones capturado en cada sync.
    Los pisos (floor) definen el inicio de cada zona; el techo de Z5 es la FC max.
    """
    from trailcoach.db.models import AthleteSourceAccount

    athlete = resolve_athlete(db)
    account = (
        db.query(AthleteSourceAccount)
        .filter(
            AthleteSourceAccount.athlete_id == athlete.id,
            AthleteSourceAccount.source == "garmin_connect",
        )
        .first()
    )
    cursor = (account.cursor_json or {}) if account else {}
    zones = (cursor.get("device_hr_zones") or {}).get("zones")
    if not zones:
        return {"sports": {}, "as_of": None}
    out: dict = {}
    for z in zones:
        floors = [z.get(f"zone{i}Floor") for i in range(1, 6)]
        if any(f is None for f in floors):
            continue
        hrmax = z.get("maxHeartRateUsed")
        ranges = []
        for i, floor in enumerate(floors):
            upper = floors[i + 1] - 1 if i < 4 else hrmax
            ranges.append({"zone": i + 1, "from_bpm": floor, "to_bpm": upper})
        out[z.get("sport", "DEFAULT")] = {
            "ranges": ranges,
            "lthr_bpm": z.get("lactateThresholdHeartRateUsed"),
            "hr_max_bpm": hrmax,
            "resting_hr_bpm": z.get("restingHeartRateUsed"),
        }
    return {"sports": out, "as_of": (cursor.get("device_hr_zones") or {}).get("fetched_at")}


@app.get("/v1/athlete-thresholds")
def list_thresholds(db: DbSession):
    """Return the versioned threshold history for the configured athlete."""
    athlete = resolve_athlete(db)
    if not athlete:
        raise HTTPException(404, "No athlete configured")
    rows = (
        db.query(AthleteThreshold)
        .filter(AthleteThreshold.athlete_id == athlete.id)
        .order_by(AthleteThreshold.kind, AthleteThreshold.valid_from)
        .all()
    )
    return [
        {
            "kind": r.kind,
            "value": float(r.value),
            "unit": r.unit,
            "valid_from": r.valid_from.isoformat(),
            "valid_to": r.valid_to.isoformat() if r.valid_to else None,
            "source": r.source,
        }
        for r in rows
    ]


@app.get("/v1/weekly-load")
def weekly_load(db: DbSession, weeks: int = 12):
    """Aggregated weekly load/volume from DailyLoad for charts."""
    from collections import defaultdict
    from typing import Any

    athlete = resolve_athlete(db)
    if not athlete:
        raise HTTPException(404, "No athlete configured")
    today = date.today()
    start = today - timedelta(weeks=weeks)
    rows = (
        db.query(DailyLoad)
        .filter(
            DailyLoad.athlete_id == athlete.id,
            DailyLoad.date >= start,
            DailyLoad.date <= today,
        )
        .order_by(DailyLoad.date)
        .all()
    )
    agg: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "load": 0.0,
            "distance_m": 0.0,
            "ascent_m": 0.0,
            "duration_s": 0.0,
            "n_activities": 0,
        }
    )
    for r in rows:
        y, w, _ = r.date.isocalendar()
        key = f"{y}-W{w:02d}"
        agg[key]["load"] += float(r.load_primary or 0)
        agg[key]["distance_m"] += float(r.distance_m or 0)
        agg[key]["ascent_m"] += float(r.ascent_m or 0)
        agg[key]["duration_s"] += float(r.duration_s or 0)
        agg[key]["n_activities"] += int(r.n_activities or 0)
    return [
        {
            "week": key,
            "load": round(v["load"], 2),
            "distance_km": round(v["distance_m"] / 1000, 2),
            "ascent_m": round(v["ascent_m"], 2),
            "duration_h": round(v["duration_s"] / 3600, 2),
            "activities": v["n_activities"],
        }
        for key, v in sorted(agg.items())
    ]
