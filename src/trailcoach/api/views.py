"""Endpoints de las vistas del dashboard: recuperación, intensidad, marcas, carrera y coach."""

from __future__ import annotations

from collections import OrderedDict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import numpy as np
import polars as pl
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from trailcoach.api.context import resolve_athlete
from trailcoach.core.config import settings
from trailcoach.db.models import (
    Activity,
    ActivityLoad,
    ActivitySourceMetric,
    ActivityStreamSet,
    ActivityZoneTime,
    Athlete,
    Injury,
    RaceGoal,
    WellnessDaily,
)
from trailcoach.db.session import get_db
from trailcoach.training.best_efforts import DISTANCES_M, best_time_for_distance, vdot
from trailcoach.training.engine import activity_day_py
from trailcoach.training.intensity import decoupling_pct, weekly_distribution, zone_seconds
from trailcoach.training.load import diagnose_activity_load
from trailcoach.training.race_plan import build_plan
from trailcoach.training.recovery import recovery_insights, wellness_series
from trailcoach.training.threshold_estimation import best_mean, guard_speed
from trailcoach.training.thresholds import get_thresholds

router = APIRouter()

INTENSITY_SPORTS = {"running", "trail_running", "hiking", "walking", "cycling"}
TRAIL_SPORTS = {"trail_running", "hiking", "running"}
ROAD_SUBSPORTS = {None, "generic", "track", "road", "street"}

_STREAM_CACHE_MAX_ENTRIES = 64
_stream_cache: OrderedDict[str, dict[str, np.ndarray]] = OrderedDict()


def _athlete(db: Session) -> Athlete:
    return resolve_athlete(db)


def _streams(ss: ActivityStreamSet, cols: tuple[str, ...]) -> dict[str, np.ndarray] | None:
    key = f"{ss.sha256}:{','.join(cols)}"
    if key in _stream_cache:
        _stream_cache.move_to_end(key)
        return _stream_cache[key]
    path = settings.processed_root_path / ss.storage_path
    if not path.exists():
        return None
    schema = pl.read_parquet_schema(path)
    present = [c for c in cols if c in schema]
    if "t_s" not in present:
        return None
    df = pl.read_parquet(path, columns=present)
    out = {c: df[c].cast(pl.Float64).to_numpy() for c in present}
    _stream_cache[key] = out
    while len(_stream_cache) > _STREAM_CACHE_MAX_ENTRIES:
        _stream_cache.popitem(last=False)
    return out


def _activities_with_streams(db, athlete_id, start: date, sports: set[str]):
    q = (
        db.query(Activity, ActivityStreamSet)
        .join(ActivityStreamSet, ActivityStreamSet.activity_id == Activity.id)
        .filter(
            Activity.athlete_id == athlete_id,
            Activity.superseded_by.is_(None),
            Activity.sport.in_(sports),
            Activity.start_time_utc >= datetime.combine(start, datetime.min.time()),
        )
        .order_by(Activity.start_time_utc)
    )
    seen: set = set()
    for a, ss in q.all():
        if a.id in seen:
            continue
        seen.add(a.id)
        yield a, ss


@router.get("/v1/recovery")
def recovery(days: int = 90) -> dict[str, Any]:
    with get_db() as db:
        athlete = _athlete(db)
        today = date.today()
        series = wellness_series(db, athlete.id, days, today)
        return {
            "series": series,
            "insights": [i.__dict__ for i in recovery_insights(series, today)],
        }


@router.get("/v1/activities/{activity_id}/metrics")
def activity_metrics(activity_id: UUID) -> dict[str, Any]:
    """Métricas calculadas de una actividad: cargas, zonas, ritmo y desacople."""
    with get_db() as db:
        a = db.get(Activity, activity_id)
        if a is None:
            raise HTTPException(404, "Activity not found")
        loads = [
            {"method": lo.method, "value": round(float(lo.value), 1), "primary": lo.is_primary}
            for lo in db.query(ActivityLoad).filter(ActivityLoad.activity_id == activity_id)
        ]
        dist_km = float(a.distance_m) / 1000 if a.distance_m else None
        moving_s = float(a.duration_moving_s or a.duration_elapsed_s or 0) or None
        out: dict[str, Any] = {
            "loads": sorted(loads, key=lambda x: (not x["primary"], x["method"])),
            "pace_min_km": moving_s / 60 / dist_km if moving_s and dist_km else None,
            "zones_lthr": None,
            "lthr": None,
            "decoupling_pct": None,
            "device_hr_zones": [],
            "device": {},
            "missing_reasons": [],
        }
        for sm in db.query(ActivitySourceMetric).filter(
            ActivitySourceMetric.activity_id == activity_id,
            ActivitySourceMetric.metric.in_(DEVICE_METRICS),
        ):
            out["device"].setdefault(sm.metric, float(sm.value))
        zt = (
            db.query(ActivityZoneTime)
            .filter(
                ActivityZoneTime.activity_id == activity_id,
                ActivityZoneTime.zone_kind == "heart_rate",
            )
            .order_by(ActivityZoneTime.source, ActivityZoneTime.zone_index)
            .all()
        )
        if zt:
            src = zt[0].source
            out["device_hr_zones"] = [
                {
                    "zone": z.zone_index,
                    "minutes": round(float(z.seconds) / 60, 1),
                    "upper_bpm": float(z.upper_bound) if z.upper_bound is not None else None,
                }
                for z in zt
                if z.source == src
            ]
        ss = (
            db.query(ActivityStreamSet).filter(ActivityStreamSet.activity_id == activity_id).first()
        )
        cols = ("t_s", "hr_bpm", "speed_mps", "altitude_m", "distance_m")
        st = _streams(ss, cols) if ss else None
        out["trail"] = None
        if st is not None and "altitude_m" in st and "distance_m" in st and a.sport in TRAIL_SPORTS:
            from trailcoach.training.trail import best_vam, climb_split, eccentric_load_estimate

            t, alt, dist = st["t_s"], st["altitude_m"], st["distance_m"]
            split = climb_split(t, alt, dist)
            duration_s = float(a.duration_moving_s or a.duration_elapsed_s or 0) or None
            from trailcoach.training.segments import extract_climbs, find_repeats_in_activity

            hr = st.get("hr_bpm")
            climbs = extract_climbs(t, alt, dist, hr)
            repeats = find_repeats_in_activity(climbs)
            out["trail"] = {
                **split,
                "best_vam_mh": best_vam(t, alt),
                "eccentric_load_est": eccentric_load_estimate(
                    float(a.descent_m or 0) or None, duration_s
                ),
                "eccentric_is_estimate": True,
                "climbs": climbs,
                "climb_repeats": [
                    {"reps": [climbs[i] for i in group], "count": len(group)}
                    for group in repeats
                ],
            }
        if st and "hr_bpm" in st:
            lthr = get_thresholds(db, a.athlete_id, activity_day_py(a)).get("lthr_bpm")
            if lthr is not None:
                out["lthr"] = float(lthr.value)
                z = zone_seconds(st["t_s"], st["hr_bpm"], float(lthr.value))
                out["zones_lthr"] = {k: round(v / 60, 1) for k, v in z.items()}
            if "speed_mps" in st and a.sport == "running":
                out["decoupling_pct"] = decoupling_pct(st["t_s"], st["speed_mps"], st["hr_bpm"])
        if not loads:
            if ss is None:
                out["missing_reasons"] = ["missing_stream"]
            else:
                stream_path = settings.processed_root_path / ss.storage_path
                thresholds = get_thresholds(db, a.athlete_id, activity_day_py(a))
                out["missing_reasons"] = diagnose_activity_load(a, stream_path, thresholds)
        return out


@router.get("/v1/load-comparison")
def load_comparison(weeks: int = 16) -> list[dict[str, Any]]:
    """Carga semanal nativa del reloj vs carga calculada por TrailCoach.

    Son escalas distintas (EPOC de Garmin vs TSS): no se suman ni se equiparan;
    la comparación sirve para revisar que ambas tendencias se mueven juntas.
    """
    with get_db() as db:
        athlete = _athlete(db)
        start = datetime.combine(date.today() - timedelta(weeks=weeks), datetime.min.time())
        rows = (
            db.query(Activity, ActivitySourceMetric, ActivityLoad)
            .join(
                ActivitySourceMetric,
                (ActivitySourceMetric.activity_id == Activity.id)
                & (ActivitySourceMetric.metric == "training_load_native")
                & (ActivitySourceMetric.source == Activity.primary_source),
            )
            .join(
                ActivityLoad,
                (ActivityLoad.activity_id == Activity.id) & (ActivityLoad.is_primary.is_(True)),
            )
            .filter(
                Activity.athlete_id == athlete.id,
                Activity.superseded_by.is_(None),
                Activity.start_time_utc >= start,
            )
            .all()
        )
        agg: dict[str, dict[str, float]] = {}
        for a, sm, load in rows:
            y, w, _ = a.start_time_utc.isocalendar()
            key = f"{y}-W{w:02d}"
            cur = agg.setdefault(key, {"garmin": 0.0, "trailcoach": 0.0, "n": 0})
            cur["garmin"] += float(sm.value)
            cur["trailcoach"] += float(load.value)
            cur["n"] += 1
        return [
            {
                "week": key,
                "garmin_load": round(v["garmin"], 1),
                "trailcoach_load": round(v["trailcoach"], 1),
                "activities": int(v["n"]),
            }
            for key, v in sorted(agg.items())
        ]


@router.get("/v1/training-effect")
def training_effect(weeks: int = 16) -> list[dict[str, Any]]:
    """Efecto de entrenamiento semanal reportado por el reloj (escala 0-5)."""
    with get_db() as db:
        athlete = _athlete(db)
        start = datetime.combine(date.today() - timedelta(weeks=weeks), datetime.min.time())
        rows = (
            db.query(Activity, ActivitySourceMetric)
            .join(
                ActivitySourceMetric,
                (ActivitySourceMetric.activity_id == Activity.id)
                & (ActivitySourceMetric.metric.in_(TE_METRICS))
                & (ActivitySourceMetric.source == Activity.primary_source),
            )
            .filter(
                Activity.athlete_id == athlete.id,
                Activity.superseded_by.is_(None),
                Activity.start_time_utc >= start,
            )
            .all()
        )
        per_activity: dict[Any, dict[str, Any]] = {}
        for a, sm in rows:
            cur = per_activity.setdefault(
                a.id, {"start": a.start_time_utc, "aerobic": None, "anaerobic": None}
            )
            cur["aerobic" if sm.metric == "aerobic_training_effect" else "anaerobic"] = float(
                sm.value
            )
        agg: dict[str, dict[str, Any]] = {}
        for item in per_activity.values():
            y, w, _ = item["start"].isocalendar()
            key = f"{y}-W{w:02d}"
            cur = agg.setdefault(key, {"aerobic": [], "anaerobic": []})
            if item["aerobic"] is not None:
                cur["aerobic"].append(item["aerobic"])
            if item["anaerobic"] is not None:
                cur["anaerobic"].append(item["anaerobic"])
        out = []
        for key, v in sorted(agg.items()):
            out.append(
                {
                    "week": key,
                    "aerobic_avg": round(sum(v["aerobic"]) / len(v["aerobic"]), 2)
                    if v["aerobic"]
                    else None,
                    "aerobic_max": round(max(v["aerobic"]), 1) if v["aerobic"] else None,
                    "anaerobic_avg": round(sum(v["anaerobic"]) / len(v["anaerobic"]), 2)
                    if v["anaerobic"]
                    else None,
                    "sessions": len(v["aerobic"]),
                }
            )
        return out


TE_METRICS = ("aerobic_training_effect", "anaerobic_training_effect")


# --- Sincronización manual desde el dashboard ---------------------------------

_sync_state: dict[str, Any] = {
    "running": False,
    "started_at": None,
    "finished_at": None,
    "exit_code": None,
    "process": None,
}


def _sync_status() -> dict[str, Any]:
    proc = _sync_state.get("process")
    if proc is not None and _sync_state["running"]:
        code = proc.poll()
        if code is not None:
            _sync_state["running"] = False
            _sync_state["exit_code"] = code
            _sync_state["finished_at"] = datetime.now().isoformat(timespec="seconds")
            _sync_state["process"] = None
    return {k: v for k, v in _sync_state.items() if k != "process"}


@router.get("/v1/sync/status")
def sync_status() -> dict[str, Any]:
    """Estado de la última sincronización lanzada desde el dashboard."""
    return _sync_status()


@router.post("/v1/sync")
def sync_now() -> dict[str, Any]:
    """Lanza `sync-daily` en segundo plano (misma lógica de la tarea programada).

    Corre como proceso aparte para no bloquear la API: la importación de
    Garmin puede tardar minutos. Solo una sincronización a la vez.
    """
    import subprocess
    import sys

    _sync_status()  # refresca por si el proceso anterior ya terminó
    if _sync_state["running"]:
        return {"started": False, "reason": "ya hay una sincronización en curso", **_sync_status()}

    with get_db() as db:
        athlete = _athlete(db)
        athlete_id = str(athlete.id)

    log_dir = Path("logs")
    log_dir.mkdir(exist_ok=True)
    log_file = open(log_dir / "sync_dashboard.log", "a", encoding="utf-8")  # noqa: SIM115
    proc = subprocess.Popen(  # noqa: S603
        [
            sys.executable,
            "-m",
            "trailcoach.cli.main",
            "sync-daily",
            "--athlete-id",
            athlete_id,
        ],
        stdout=log_file,
        stderr=subprocess.STDOUT,
        cwd=str(settings.processed_root_path.parent.parent),
    )
    _sync_state.update(
        running=True,
        started_at=datetime.now().isoformat(timespec="seconds"),
        finished_at=None,
        exit_code=None,
        process=proc,
    )
    return {"started": True, **_sync_status()}


@router.get("/v1/readiness/history")
def readiness_history(days: int = 30) -> list[dict[str, Any]]:
    """Evolución diaria del readiness: HRV y sueño del día + TSB de ese día.

    Los días sin datos suficientes quedan con score None (el gráfico muestra
    el hueco) en vez de inventar valores.
    """
    from trailcoach.db.models import TrainingMetricDaily
    from trailcoach.training.state import readiness

    with get_db() as db:
        athlete = _athlete(db)
        today = date.today()
        series = wellness_series(db, athlete.id, days, today)
        tsb_by_day = {
            r.date: float(r.tsb)
            for r in db.query(TrainingMetricDaily)
            .filter(
                TrainingMetricDaily.athlete_id == athlete.id,
                TrainingMetricDaily.date >= today - timedelta(days=days),
                TrainingMetricDaily.tsb.isnot(None),
            )
            .all()
        }
        out = []
        for row in series:
            d = row["date"]
            day = date.fromisoformat(d) if isinstance(d, str) else d
            r = readiness(
                hrv_ms=row.get("hrv_ms"),
                hrv_low=row.get("hrv_baseline_low_ms"),
                hrv_high=row.get("hrv_baseline_high_ms"),
                sleep_h=row.get("sleep_h"),
                tsb=tsb_by_day.get(day),
            )
            out.append({"date": d, "score": r["score"], "label": r["label"]})
        return out


@router.get("/v1/segments/repeats")
def segment_repeats(days: int = 365) -> dict[str, Any]:
    """Subidas repetidas entre actividades, por firma de perfil (estimado, sin GPS)."""
    from trailcoach.training.segments import extract_climbs, match_across_activities

    with get_db() as db:
        athlete = _athlete(db)
        start = date.today() - timedelta(days=days)
        climbs_by_activity: dict[str, list[dict[str, Any]]] = {}
        dates: dict[str, str] = {}
        for a, ss in _activities_with_streams(db, athlete.id, start, TRAIL_SPORTS):
            st = _streams(ss, ("t_s", "altitude_m", "distance_m", "hr_bpm"))
            if st is None or "altitude_m" not in st or "distance_m" not in st:
                continue
            climbs = extract_climbs(
                st["t_s"], st["altitude_m"], st["distance_m"], st.get("hr_bpm")
            )
            if climbs:
                key = str(a.id)
                climbs_by_activity[key] = climbs
                dates[key] = activity_day_py(a).isoformat()
        matches = match_across_activities(climbs_by_activity)
        for m in matches:
            for e in m["entries"]:  # type: ignore[attr-defined]
                e["date"] = dates.get(e["activity_id"])  # type: ignore[attr-defined]
        matches.sort(key=lambda m: -int(str(m["times_repeated"])))
        return {
            "segments": matches,
            "matching": "perfil_estimado",
            "note": "Coincidencia heurística por perfil (distancia, desnivel y pendiente); "
            "los streams no guardan GPS, por lo que se etiqueta como estimado.",
        }


@router.get("/v1/weekly-intensity")
def weekly_intensity(weeks: int = 16) -> list[dict[str, Any]]:
    with get_db() as db:
        athlete = _athlete(db)
        start = date.today() - timedelta(weeks=weeks)
        per: list[tuple[date, dict[str, float]]] = []
        for a, ss in _activities_with_streams(db, athlete.id, start, INTENSITY_SPORTS):
            day = activity_day_py(a)
            lthr = get_thresholds(db, athlete.id, day).get("lthr_bpm")
            st = _streams(ss, ("t_s", "hr_bpm"))
            if lthr is None or st is None or "hr_bpm" not in st:
                continue
            per.append((day, zone_seconds(st["t_s"], st["hr_bpm"], float(lthr.value))))
        return weekly_distribution(per)


VDOT_KEYS = ("5k", "10k", "21k")
HIGHER_IS_BETTER = {"20min_mps", "vdot"}
DEVICE_METRICS = (
    "aerobic_training_effect",
    "anaerobic_training_effect",
    "rpe",
    "feel_pct",
    "calories_kcal",
    "training_load_native",
)


@router.get("/v1/best-efforts")
def best_efforts(days: int = 730) -> dict[str, Any]:
    """Mejores tiempos por distancia y mejor ritmo de 20 min (carrera en ruta/pista)."""
    with get_db() as db:
        athlete = _athlete(db)
        start = date.today() - timedelta(days=days)
        efforts: list[dict[str, Any]] = []
        for a, ss in _activities_with_streams(db, athlete.id, start, {"running"}):
            if a.sub_sport not in ROAD_SUBSPORTS:
                continue
            st = _streams(ss, ("t_s", "distance_m", "speed_mps"))
            if st is None:
                continue
            row: dict[str, Any] = {
                "activity_id": str(a.id),
                "date": activity_day_py(a).isoformat(),
                "sub_sport": a.sub_sport,
            }
            if "distance_m" in st:
                for k, d in DISTANCES_M.items():
                    row[k] = best_time_for_distance(st["t_s"], st["distance_m"], d)
                vals = [vdot(DISTANCES_M[k], row[k]) for k in VDOT_KEYS if row.get(k) is not None]
                row["vdot"] = max([v for v in vals if v is not None], default=None)
            if "speed_mps" in st and a.sport == "running":
                ok = guard_speed(st["t_s"], st["speed_mps"])
                row["20min_mps"] = best_mean(st["t_s"][ok], st["speed_mps"][ok], 1200)
            efforts.append(row)

        keys = [*DISTANCES_M, "20min_mps", "vdot"]
        cutoff = (date.today() - timedelta(days=90)).isoformat()

        def best(rows: list[dict[str, Any]], k: str) -> dict[str, Any] | None:
            vals = [r for r in rows if r.get(k)]
            if not vals:
                return None
            pick = max if k in HIGHER_IS_BETTER else min
            r = pick(vals, key=lambda x: x[k])
            return {"value": r[k], "date": r["date"], "activity_id": r["activity_id"]}

        monthly: dict[str, dict[str, Any]] = {}
        for r in efforts:
            m = r["date"][:7]
            cur = monthly.setdefault(m, {"month": m})
            for k in keys:
                v = r.get(k)
                if v is None:
                    continue
                better = cur.get(k) is None or (v > cur[k] if k in HIGHER_IS_BETTER else v < cur[k])
                if better:
                    cur[k] = v
        device_rows = (
            db.query(WellnessDaily.date, WellnessDaily.vo2max)
            .filter(
                WellnessDaily.athlete_id == athlete.id,
                WellnessDaily.vo2max.isnot(None),
                WellnessDaily.date >= start,
            )
            .order_by(WellnessDaily.date)
            .all()
        )
        for d, v in device_rows:
            monthly.setdefault(d.isoformat()[:7], {"month": d.isoformat()[:7]})["vo2max_device"] = (
                float(v)
            )
        latest = device_rows[-1] if device_rows else None
        return {
            "vo2max_device": (
                {"value": float(latest[1]), "date": latest[0].isoformat()} if latest else None
            ),
            "all_time": {k: best(efforts, k) for k in keys},
            "last_90d": {k: best([r for r in efforts if r["date"] >= cutoff], k) for k in keys},
            "monthly": [monthly[m] for m in sorted(monthly)],
        }


class RaceGoalIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    race_date: date
    distance_km: float = Field(gt=0, le=400)
    ascent_m: float | None = Field(default=None, ge=0, le=30000)
    target_time_h: float | None = Field(default=None, gt=0, le=100)
    kind: str = Field(default="trail", pattern="^(trail|running)$")


def _race_payload(db, athlete: Athlete, goal: RaceGoal) -> dict[str, Any]:
    from trailcoach.api.main import athlete_state_data

    today = date.today()
    state = athlete_state_data(db, athlete)
    start = today - timedelta(days=28)
    acts = (
        db.query(Activity)
        .filter(
            Activity.athlete_id == athlete.id,
            Activity.superseded_by.is_(None),
            Activity.sport.in_({"running", "trail_running", "hiking"}),
            Activity.start_time_utc >= datetime.combine(start, datetime.min.time()),
        )
        .all()
    )
    longest = max(acts, key=lambda a: float(a.duration_moving_s or 0), default=None)
    last28 = state["last_28d"]
    # ritmo-esfuerzo real del atleta: actividades largas de los últimos 90 días
    from trailcoach.training.race_plan import effort_ratio

    start90 = today - timedelta(days=90)
    acts90 = (
        db.query(Activity)
        .filter(
            Activity.athlete_id == athlete.id,
            Activity.superseded_by.is_(None),
            Activity.sport.in_({"running", "trail_running", "hiking"}),
            Activity.start_time_utc >= datetime.combine(start90, datetime.min.time()),
        )
        .all()
    )
    ratios = [
        r
        for a in acts90
        if (
            r := effort_ratio(
                float(a.distance_m or 0) / 1000,
                float(a.ascent_m or 0),
                float(a.duration_moving_s or 0) / 3600,
            )
        )
        is not None
    ]
    plan = build_plan(
        today=today,
        race_date=goal.race_date,
        distance_km=float(goal.distance_km),
        ascent_m=float(goal.ascent_m) if goal.ascent_m is not None else None,
        target_time_h=float(goal.target_time_h) if goal.target_time_h is not None else None,
        ctl=float(state["fitness"]["ctl"]) if state["fitness"] else None,
        tsb=float(state["form"]["tsb"]) if state["form"] else None,
        weekly_avg_km=last28["distance_km"] / 4,
        weekly_avg_ascent_m=last28["ascent_m"] / 4,
        longest_h_28d=float(longest.duration_moving_s or 0) / 3600 if longest else 0.0,
        longest_km_28d=float(longest.distance_m or 0) / 1000 if longest else 0.0,
        effort_ratios=ratios,
    )
    return {
        "goal": {
            "name": goal.name,
            "race_date": goal.race_date.isoformat(),
            "distance_km": float(goal.distance_km),
            "ascent_m": float(goal.ascent_m) if goal.ascent_m is not None else None,
            "target_time_h": float(goal.target_time_h) if goal.target_time_h is not None else None,
            "kind": goal.kind,
        },
        "plan": plan,
    }


def _next_goal(db: Session, athlete: Athlete) -> RaceGoal | None:
    return (
        db.query(RaceGoal)
        .filter(RaceGoal.athlete_id == athlete.id, RaceGoal.race_date >= date.today())
        .order_by(RaceGoal.race_date)
        .first()
    )


def race_goal_data(db, athlete: Athlete) -> dict[str, Any] | None:
    goal = _next_goal(db, athlete)
    return _race_payload(db, athlete, goal) if goal else None


@router.get("/v1/race-goal")
def get_race_goal() -> dict[str, Any]:
    with get_db() as db:
        return {"race": race_goal_data(db, _athlete(db))}


@router.put("/v1/race-goal")
def put_race_goal(body: RaceGoalIn) -> dict[str, Any]:
    with get_db() as db:
        athlete = _athlete(db)
        goal = _next_goal(db, athlete)
        if goal is None:
            goal = RaceGoal(athlete_id=athlete.id)
            db.add(goal)
        goal.name = body.name
        goal.race_date = body.race_date
        goal.distance_km = body.distance_km
        goal.ascent_m = body.ascent_m
        goal.target_time_h = body.target_time_h
        goal.kind = body.kind
        db.flush()
        return {"race": _race_payload(db, athlete, goal)}


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=2000)


class InjuryIn(BaseModel):
    start_date: date
    zone: str = Field(min_length=2, max_length=64)
    kind: str = Field(default="molestia", pattern="^(molestia|dolor|lesion)$")
    severity: int = Field(ge=1, le=5)
    notes: str | None = Field(default=None, max_length=500)


def _injury_dict(i: Injury) -> dict[str, Any]:
    return {
        "id": str(i.id),
        "start_date": i.start_date.isoformat(),
        "end_date": i.end_date.isoformat() if i.end_date else None,
        "zone": i.zone,
        "kind": i.kind,
        "severity": i.severity,
        "notes": i.notes,
        "days_active": (date.today() - i.start_date).days if i.end_date is None else None,
    }


@router.get("/v1/injuries")
def list_injuries(include_resolved: bool = True) -> dict[str, Any]:
    """Lesiones y molestias autoreportadas; activas primero."""
    with get_db() as db:
        athlete = _athlete(db)
        q = db.query(Injury).filter(Injury.athlete_id == athlete.id)
        if not include_resolved:
            q = q.filter(Injury.end_date.is_(None))
        rows = q.order_by(Injury.end_date.is_(None).desc(), Injury.start_date.desc()).all()
        return {"injuries": [_injury_dict(i) for i in rows]}


@router.post("/v1/injuries")
def create_injury(body: InjuryIn) -> dict[str, Any]:
    if body.start_date > date.today():
        raise HTTPException(422, "start_date no puede ser futura")
    with get_db() as db:
        athlete = _athlete(db)
        injury = Injury(
            athlete_id=athlete.id,
            start_date=body.start_date,
            zone=body.zone.strip(),
            kind=body.kind,
            severity=body.severity,
            notes=body.notes,
        )
        db.add(injury)
        db.flush()
        return {"injury": _injury_dict(injury)}


@router.put("/v1/injuries/{injury_id}/resolve")
def resolve_injury(injury_id: UUID) -> dict[str, Any]:
    with get_db() as db:
        injury = db.get(Injury, injury_id)
        if injury is None:
            raise HTTPException(404, "Lesión no encontrada")
        if injury.end_date is None:
            injury.end_date = date.today()
            db.flush()
        return {"injury": _injury_dict(injury)}


@router.delete("/v1/injuries/{injury_id}")
def delete_injury(injury_id: UUID) -> dict[str, Any]:
    with get_db() as db:
        injury = db.get(Injury, injury_id)
        if injury is None:
            raise HTTPException(404, "Lesión no encontrada")
        db.delete(injury)
        db.flush()
        return {"deleted": str(injury_id)}


@router.get("/v1/coach/overview")
def coach_overview() -> dict[str, Any]:
    """Resumen de todos los atletas para la vista de entrenador (B5-lite).

    Privacidad: NO incluye ciclo menstrual — compartirlo con el entrenador
    es un alcance de consentimiento separado que requiere auth (B3).
    """
    from trailcoach.api.main import athlete_state_data

    def _f(v: Any) -> float | None:
        try:
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    with get_db() as db:
        athletes = []
        for athlete in db.query(Athlete).order_by(Athlete.created_at).all():
            st = athlete_state_data(db, athlete)
            insights = st.get("insights") or []
            injuries = [
                i for i in (st.get("injuries") or []) if not i.get("end_date")
            ]
            athletes.append(
                {
                    "id": str(athlete.id),
                    "display_name": athlete.display_name,
                    "readiness": st.get("readiness"),
                    "ctl": _f((st.get("fitness") or {}).get("ctl")),
                    "atl": _f((st.get("fatigue") or {}).get("atl")),
                    "tsb": _f((st.get("form") or {}).get("tsb")),
                    "acwr": st.get("acwr"),
                    "last_7d": st.get("last_7d"),
                    "active_injuries": injuries,
                    "n_warnings": sum(
                        1 for i in insights if i.get("level") in ("warn", "alert")
                    ),
                }
            )
        return {"athletes": athletes, "as_of": date.today().isoformat()}


@router.get("/v1/ask/usage")
def ask_usage() -> dict[str, Any]:
    """Consumo de tokens del Coach IA en el mes actual (registro local)."""
    from trailcoach.ai.coach import monthly_usage, today_usage

    out = monthly_usage()
    out["today"] = today_usage()
    # referencia de cuota gratuita (plan sin facturacion de AI Studio):
    # flash-lite ~500 consultas/dia por proyecto; los flash no-lite solo ~20.
    out["free_tier_reference"] = {
        "flash_lite_rpd": 500,
        "note": (
            "Cuota gratuita aproximada de Gemini flash-lite: 500 consultas/dia "
            "por proyecto (se reinicia medianoche hora del Pacifico)."
        ),
    }
    return out


@router.post("/v1/ask")
def ask_coach(body: AskIn) -> dict[str, Any]:
    from trailcoach.ai.coach import ask
    from trailcoach.api.main import athlete_state_data

    with get_db() as db:
        athlete = _athlete(db)
        context = athlete_state_data(db, athlete)
        context["race_goal"] = race_goal_data(db, athlete)
        context["intensity_last_4_weeks"] = weekly_intensity(weeks=4)
        rec = wellness_series(db, athlete.id, 14, date.today())
        context["recovery_last_14d"] = rec
        # actividades recientes: el coach debe poder responder por km,
        # desnivel y tiempo de cada sesion (feedback Esteban 2026-12-07)
        desde = datetime.combine(date.today() - timedelta(days=21), datetime.min.time())
        acts = (
            db.query(Activity, ActivityLoad)
            .outerjoin(
                ActivityLoad,
                (ActivityLoad.activity_id == Activity.id) & ActivityLoad.is_primary.is_(True),
            )
            .filter(
                Activity.athlete_id == athlete.id,
                Activity.superseded_by.is_(None),
                Activity.start_time_utc >= desde,
            )
            .order_by(Activity.start_time_utc.desc())
            .limit(30)
            .all()
        )
        context["activities_last_21d"] = [
            {
                "date": activity_day_py(a).isoformat(),
                "sport": a.sport,
                "name": a.name,
                "distance_km": round(a.distance_m / 1000, 2) if a.distance_m else 0,
                "ascent_m": round(a.ascent_m) if a.ascent_m else 0,
                "duration_min": round(a.duration_elapsed_s / 60) if a.duration_elapsed_s else 0,
                "load": (
                    round(float(al.value), 1) if al is not None and al.value is not None else None
                ),
            }
            for a, al in acts
        ]
    return ask(body.question, context)
