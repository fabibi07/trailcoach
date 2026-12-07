"""CLI for TrailCoach."""

import json
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import UUID

import click

from trailcoach.core.config import env_value, settings
from trailcoach.db.init_db import main as init_db_main
from trailcoach.db.models import Athlete, AthleteSourceAccount, DedupeReview, SourceActivity
from trailcoach.db.session import SessionLocal
from trailcoach.ingest.orchestrator import IngestionOrchestrator
from trailcoach.ingest.raw_store import RawStore
from trailcoach.ingest.reprocess import backfill_stream_quality, reprocess_activity_metrics
from trailcoach.providers.fit_parser import FitParser
from trailcoach.sources.garmin_connect import DEFAULT_KEY_ENV, GarminConnectProvider
from trailcoach.sources.garmin_fit import GarminFitProvider
from trailcoach.sources.registry import SourceProviderRegistry
from trailcoach.training.engine import recalculate_athlete
from trailcoach.training.thresholds import estimate_and_apply, set_threshold

LOAD_REASON_ES = {
    "missing_stream": "sin stream de datos",
    "missing_stream_file": "archivo de stream no encontrado",
    "unreadable_stream": "stream ilegible",
    "invalid_duration": "duración inválida",
    "no_supported_load_input": "sin pulso, velocidad ni potencia utilizables",
    "missing_ftp_pace_mps": "falta ritmo umbral para la fecha",
    "missing_ftp_power_w": "falta potencia umbral para la fecha",
    "missing_lthr_bpm": "falta FC umbral (LTHR) para la fecha",
    "missing_hr_max_bpm": "falta FC máxima para la fecha",
    "missing_resting_hr_bpm": "falta FC en reposo para la fecha",
    "invalid_hr_thresholds": "umbrales de pulso inconsistentes",
    "missing_hr": "sin pulso",
    "load_calculation_inconclusive": "causa no determinada",
}


def load_reason_label(code: str) -> str:
    return LOAD_REASON_ES.get(code, code)


@click.group()
def cli():
    """TrailCoach command line interface."""
    pass


cli.add_command(init_db_main, name="init-db")


@cli.command()
@click.option("--name", required=True, help="Athlete display name.")
@click.option("--sex", type=click.Choice(["M", "F", None]), default=None, help="Sex (M/F).")
@click.option("--tz", default="UTC", help="Default timezone.")
def create_athlete(name: str, sex: str | None, tz: str):
    """Create the (single) athlete record."""
    db = SessionLocal()
    try:
        athlete = Athlete(display_name=name, sex=sex, tz_default=tz)
        db.add(athlete)
        db.commit()
        click.echo(f"Created athlete {athlete.id}")
    finally:
        db.close()


@cli.command()
@click.argument(
    "path",
    type=click.Path(exists=True, file_okay=False, dir_okay=True, path_type=Path),
)
@click.option("--athlete-id", required=True, help="Athlete UUID.")
@click.option("--dry-run", is_flag=True, help="Parse but do not write to DB.")
@click.option("--ext", default=".fit", help="File extension to ingest.")
def ingest_fitfiles(path: Path, athlete_id: str, dry_run: bool, ext: str):
    """Ingest all .fit files from a directory."""
    athlete_uuid = UUID(athlete_id)
    store = RawStore()
    parser = FitParser(store)
    db = SessionLocal()
    files = sorted(path.rglob(f"*{ext}"))
    if not files:
        click.echo(f"No {ext} files found in {path}")
        return

    click.echo(f"Found {len(files)} files.")
    created = 0
    existing = 0
    failed = 0
    try:
        for f in files:
            if dry_run:
                # simulación real: no se almacena el archivo ni se toca la base
                click.echo(f"[dry-run] {f}")
                continue
            try:
                raw = store.store_file(
                    db=db,
                    file_path=f,
                    source="fitfile",
                    kind="fit",
                    athlete_id=athlete_uuid,
                    extension=".fit",
                )
                parsed = parser.parse_to_source_activity(db, raw, athlete_uuid)
                # transacción por archivo: un FIT malo no deja datos parciales
                # ni arrastra el trabajo de los archivos anteriores
                db.commit()
                activity_id = parsed.activity.id if parsed.activity else "n/a"
                click.echo(f"  ok: {f.name} -> {activity_id}")
                created += 1
            except Exception as e:
                db.rollback()
                failed += 1
                click.echo(f"  FAIL: {f.name} -> {e}", err=True)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    click.echo(f"Created {created}, existing {existing}, failed {failed}.")


@cli.command("ingest-garmin-fit")
@click.argument(
    "path",
    type=click.Path(exists=True, file_okay=False, dir_okay=True, path_type=Path),
)
@click.option("--athlete-id", required=True, help="Athlete UUID.")
@click.option("--incremental", is_flag=True, help="Only import files newer than the cursor.")
@click.option("--from-date", type=click.DateTime(formats=["%Y-%m-%d"]), default=None)
@click.option("--to-date", type=click.DateTime(formats=["%Y-%m-%d"]), default=None)
def ingest_garmin_fit(
    path: Path,
    athlete_id: str,
    incremental: bool,
    from_date: datetime | None,
    to_date: datetime | None,
):
    """Ingest Garmin .fit exports through the multi-source pipeline (dedup + provenance)."""
    athlete_uuid = UUID(athlete_id)
    db = SessionLocal()
    try:
        account = (
            db.query(AthleteSourceAccount)
            .filter_by(athlete_id=athlete_uuid, source=GarminFitProvider.source)
            .first()
        )
        if account is None:
            account = AthleteSourceAccount(
                athlete_id=athlete_uuid,
                source=GarminFitProvider.source,
                display_name="Garmin FIT export",
            )
            db.add(account)
        account.auth_json = {**(account.auth_json or {}), "import_dir": str(path.resolve())}
        db.flush()

        summary = IngestionOrchestrator(db).run(
            account,
            GarminFitProvider(),
            mode="incremental" if incremental else "initial",
            start=from_date.date() if from_date else None,
            end=to_date.date() if to_date else None,
        )
        db.commit()
        click.echo(
            f"{summary.source} [{summary.mode}] created={summary.created} "
            f"linked={summary.linked} review={summary.reviewed} "
            f"reimported={summary.reimported} failed={summary.failed}"
        )
        for err in summary.errors:
            click.echo(f"  error: {err}", err=True)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@cli.command("ingest-garmin-connect")
@click.option("--athlete-id", required=True, help="UUID del atleta.")
@click.option("--incremental", is_flag=True, help="Solo lo nuevo desde el cursor de la cuenta.")
@click.option("--from-date", type=click.DateTime(formats=["%Y-%m-%d"]), default=None)
@click.option("--to-date", type=click.DateTime(formats=["%Y-%m-%d"]), default=None)
@click.option("--no-wellness", is_flag=True, help="No importar bienestar diario.")
def ingest_garmin_connect(
    athlete_id: str,
    incremental: bool,
    from_date: datetime | None,
    to_date: datetime | None,
    no_wellness: bool,
):
    """Importa actividades (FIT) y bienestar desde la API Personal de Garmin Connect.

    La API key se lee de la variable GARMIN_PERSONAL_API_KEY (entorno o .env).
    """
    athlete_uuid = UUID(athlete_id)
    secret = settings.garmin_personal_api_key
    db = SessionLocal()
    try:
        account = (
            db.query(AthleteSourceAccount)
            .filter_by(athlete_id=athlete_uuid, source=GarminConnectProvider.source)
            .first()
        )
        if account is None:
            account = AthleteSourceAccount(
                athlete_id=athlete_uuid,
                source=GarminConnectProvider.source,
                display_name="Garmin Connect (API Personal)",
            )
            db.add(account)
        account.auth_json = {"key_env": (account.auth_json or {}).get("key_env", DEFAULT_KEY_ENV)}
        db.flush()

        # resolucion de key por atleta: en la instancia central cada cuenta apunta
        # a su propia variable (GARMIN_KEY_*); en instancias monoatleta se usa la
        # global GARMIN_PERSONAL_API_KEY como siempre. Nunca se guarda en la BD.
        key_env = (account.auth_json or {}).get("key_env", DEFAULT_KEY_ENV)
        api_key = None
        if key_env and key_env != DEFAULT_KEY_ENV:
            api_key = env_value(key_env)
        if api_key is None:
            api_key = secret.get_secret_value() if secret else None

        provider = GarminConnectProvider(
            api_key=api_key,
            include_wellness=not no_wellness,
        )
        summary = IngestionOrchestrator(db).run(
            account,
            provider,
            mode="incremental" if incremental else "initial",
            start=from_date.date() if from_date else None,
            end=to_date.date() if to_date else None,
        )
        db.commit()
        click.echo(
            f"{summary.source} [{summary.mode}] created={summary.created} "
            f"linked={summary.linked} review={summary.reviewed} "
            f"reimported={summary.reimported} failed={summary.failed} "
            f"wellness_days={summary.wellness} wellness_metrics={summary.wellness_metrics} "
            f"auth={account.auth_status} health={account.health}"
        )
        for err in summary.errors:
            click.echo(f"  error: {err}", err=True)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@cli.command("reprocess-raw")
@click.option("--athlete-id", required=True, help="Athlete UUID.")
@click.option("--source", required=True, help="Registered source slug (e.g. garmin_fit).")
def reprocess_raw(athlete_id: str, source: str):
    """Rebuild per-source activity metrics and zone times from stored raw files."""
    provider_cls = SourceProviderRegistry.get(source)
    if provider_cls is None:
        raise click.BadParameter(
            f"unknown source {source!r}; known: {SourceProviderRegistry.list_sources()}",
            param_hint="--source",
        )
    db = SessionLocal()
    try:
        summary = reprocess_activity_metrics(db, provider_cls(), UUID(athlete_id))
        db.commit()
        click.echo(
            f"{summary.source} reprocessed={summary.processed} skipped={summary.skipped} "
            f"failed={summary.failed} metrics={summary.metrics} zone_times={summary.zone_times}"
        )
        for err in summary.errors:
            click.echo(f"  error: {err}", err=True)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@cli.command("estimate-thresholds")
@click.option("--athlete-id", required=True, help="UUID del atleta.")
@click.option("--apply", "apply_", is_flag=True, help="Guarda candidatos y umbrales efectivos.")
@click.option(
    "--stale-weeks",
    type=int,
    default=None,
    help="Semanas sin renovación antes de avisar (por defecto STALE_THRESHOLD_WEEKS o 6).",
)
def estimate_thresholds_cmd(athlete_id: str, apply_: bool, stale_weeks: int | None):
    """Estima umbrales (FC máx, LTHR, FC reposo, FTP, ritmo umbral) desde tus datos."""
    db = SessionLocal()
    try:
        summary = estimate_and_apply(db, UUID(athlete_id), apply=apply_, stale_weeks=stale_weeks)
        if apply_:
            db.commit()
        click.echo(f"candidatos={len(summary.result.candidates)} efectivos={len(summary.written)}")
        for c in summary.written:
            line = f"  {c.kind:<15} {c.valid_from:%Y-%m}  {c.value:g} {c.unit}"
            click.echo(f"{line}  ({c.source}/{c.method})")
        if summary.blocked_by_manual:
            click.echo(f"omitidos por umbral manual: {summary.blocked_by_manual}")
        if summary.result.warnings:
            click.echo(f"AVISOS ({len(summary.result.warnings)}):", err=True)
            for w in summary.result.warnings:
                click.echo(f"  {w}", err=True)
        if apply_:
            click.echo("Umbrales guardados. Ejecuta `trailcoach recalculate` para las cargas.")
        else:
            click.echo("Simulación: no se guardó nada (usa --apply).")
    finally:
        db.close()


@cli.command("set-threshold")
@click.option("--athlete-id", required=True, help="Athlete UUID.")
@click.option("--kind", required=True, help="Threshold kind (e.g. ftp_pace_mps, lthr_bpm).")
@click.option("--value", required=True, type=float, help="Threshold value.")
@click.option("--unit", default="", help="Unit of measurement.")
@click.option(
    "--valid-from",
    required=True,
    type=click.DateTime(formats=["%Y-%m-%d"]),
    help="Date from which the threshold is valid (YYYY-MM-DD).",
)
@click.option("--source", default="manual", help="Source of the value.")
@click.option("--notes", default=None, help="Optional notes.")
def set_threshold_cmd(
    athlete_id: str,
    kind: str,
    value: float,
    unit: str,
    valid_from: datetime,
    source: str,
    notes: str | None,
):
    """Insert or update a versioned athlete threshold."""
    db = SessionLocal()
    try:
        threshold = set_threshold(
            db,
            UUID(athlete_id),
            kind,
            value,
            unit,
            valid_from.date(),
            source=source,
            notes=notes,
        )
        db.commit()
        click.echo(f"Set {threshold.kind}={threshold.value} from {threshold.valid_from}")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@cli.command("seed-thresholds")
@click.argument(
    "file_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
)
@click.option("--athlete-id", required=True, help="Athlete UUID.")
def seed_thresholds(file_path: Path, athlete_id: str):
    """Seed thresholds from a JSON file (list of {kind, value, unit, valid_from, ...})."""
    data = json.loads(file_path.read_text())
    db = SessionLocal()
    try:
        for item in data:
            set_threshold(
                db,
                UUID(athlete_id),
                item["kind"],
                float(item["value"]),
                item["unit"],
                date.fromisoformat(item["valid_from"]),
                source=item.get("source", "manual"),
                notes=item.get("notes"),
                confidence=item.get("confidence"),
            )
        db.commit()
        click.echo(f"Seeded {len(data)} thresholds for athlete {athlete_id}")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@cli.command()
@click.option("--athlete-id", required=True, help="Athlete UUID.")
@click.option(
    "--from-date",
    type=click.DateTime(formats=["%Y-%m-%d"]),
    default=None,
    help="Only recompute from this date (YYYY-MM-DD).",
)
def recalculate(athlete_id: str, from_date: datetime | None):
    """Recompute activity loads, daily loads and PMC for the athlete."""
    db = SessionLocal()
    try:
        result = recalculate_athlete(
            db,
            UUID(athlete_id),
            from_date=from_date.date() if from_date else None,
            commit=True,
        )
        click.echo(f"Recalculated: {result}")
        if result["activities_without_load"]:
            missing = ", ".join(result["missing_threshold_kinds"])
            scope = (
                f"umbrales actuales faltantes: {missing}"
                if missing
                else "motivos por actividad abajo"
            )
            click.echo(
                f"AVISO: {result['activities_without_load']} actividades sin carga; {scope}. "
                "Usa `trailcoach estimate-thresholds --apply` o `set-threshold --source manual`.",
                err=True,
            )
            details = result.get("activities_without_load_details", [])
            for item in details[:10]:
                reasons = ", ".join(load_reason_label(r) for r in item["reasons"])
                click.echo(
                    f"  {item['day']} {item['sport']} {item['activity_id'][:8]}: {reasons}",
                    err=True,
                )
            if len(details) > 10:
                click.echo(f"  … y {len(details) - 10} más", err=True)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@cli.command("sync-daily")
@click.option("--athlete-id", required=True, help="UUID del atleta.")
@click.pass_context
def sync_daily(ctx: click.Context, athlete_id: str):
    """Sincronización diaria: importa lo nuevo, re-estima umbrales y recalcula la carga.

    Pensado para ejecutarse una vez al día (cron o Programador de tareas).
    """
    ctx.invoke(
        ingest_garmin_connect,
        athlete_id=athlete_id,
        incremental=True,
        from_date=None,
        to_date=None,
        no_wellness=False,
    )
    expiry_warning = garmin_key_expiry_warning(athlete_id)
    if expiry_warning:
        click.echo(f"AVISO KEY GARMIN: {expiry_warning}", err=True)
    ctx.invoke(estimate_thresholds_cmd, athlete_id=athlete_id, apply_=True, stale_weeks=None)
    ctx.invoke(recalculate, athlete_id=athlete_id, from_date=None)


@cli.command("sync-central")
@click.option("--only-athlete-id", default=None, help="Sincronizar solo este atleta (pruebas).")
@click.pass_context
def sync_central(ctx: click.Context, only_athlete_id: str | None):
    """Worker central: sincroniza TODOS los atletas con cuenta Garmin en esta BD.

    Aislamiento por atleta: un fallo en uno no detiene a los demas. Cada atleta
    reintenta una vez con backoff de 60s ante errores transitorios (429/5xx/red).
    Las keys se resuelven por atleta via auth_json["key_env"] (B6-lite).
    """
    import time as _time

    db = SessionLocal()
    try:
        q = db.query(AthleteSourceAccount).filter(
            AthleteSourceAccount.source == "garmin_connect"
        )
        if only_athlete_id:
            q = q.filter(AthleteSourceAccount.athlete_id == UUID(only_athlete_id))
        accounts = q.all()
        athlete_ids = [str(a.athlete_id) for a in accounts]
    finally:
        db.close()

    if not athlete_ids:
        click.echo("sin cuentas garmin_connect en esta BD")
        return

    click.echo(f"sync-central: {len(athlete_ids)} atletas")
    fallos = []
    for aid in athlete_ids:
        for intento in (1, 2):
            try:
                click.echo(f"--- atleta {aid[:8]} (intento {intento})")
                ctx.invoke(
                    ingest_garmin_connect,
                    athlete_id=aid,
                    incremental=True,
                    from_date=None,
                    to_date=None,
                    no_wellness=False,
                )
                expiry_warning = garmin_key_expiry_warning(aid)
                if expiry_warning:
                    click.echo(f"AVISO KEY GARMIN: {expiry_warning}", err=True)
                ctx.invoke(estimate_thresholds_cmd, athlete_id=aid, apply_=True, stale_weeks=None)
                ctx.invoke(recalculate, athlete_id=aid, from_date=None)
                break  # exito: no reintentar
            except Exception as exc:  # aislamiento: un atleta no detiene a los demas
                click.echo(f"  ERROR atleta {aid[:8]} intento {intento}: {exc}", err=True)
                if intento == 1:
                    _time.sleep(60)  # backoff ante 429/5xx/red
                else:
                    fallos.append(aid)
        _time.sleep(2)  # respiro entre atletas para no martillear la API

    if fallos:
        click.echo(f"sync-central termino con {len(fallos)} atletas fallidos", err=True)
        raise SystemExit(1)
    click.echo("sync-central completo")


def garmin_key_expiry_warning(athlete_id: UUID | str, warn_days: int = 14) -> str | None:
    """Avisa si la Personal API key vence pronto o ya venció.

    La fecha se guarda en `cursor_json["garmin_key_expires_at"]` de la cuenta
    Garmin (la escribe el onboarding o `set-garmin-key-expiry`). Garmin no la
    expone por API: se declara al crear la key.
    """
    try:
        athlete_uuid = UUID(str(athlete_id))
    except ValueError:
        return None
    db = SessionLocal()
    try:
        account = (
            db.query(AthleteSourceAccount)
            .filter(
                AthleteSourceAccount.athlete_id == athlete_uuid,
                AthleteSourceAccount.source == "garmin_connect",
            )
            .first()
        )
        if account is None:
            return None
        raw = (account.cursor_json or {}).get("garmin_key_expires_at")
        if not raw:
            return None
        try:
            expires = date.fromisoformat(str(raw)[:10])
        except ValueError:
            return None
        days = (expires - date.today()).days
        if days < 0:
            return (
                f"key vencida el {expires} — genera una nueva en Garmin Connect "
                "y actualiza el archivo de entorno de la instancia"
            )
        if days <= warn_days:
            return (
                f"key vence en {days} dias ({expires}) — renuevala en Garmin Connect"
            )
        return None
    finally:
        db.close()


@cli.command("set-consent")
@click.option("--athlete-id", required=True, help="UUID del atleta.")
@click.option(
    "--menstrual",
    type=click.Choice(["grant", "revoke"]),
    required=True,
    help="grant: autoriza captura de ciclo menstrual; revoke: la detiene.",
)
def set_consent(athlete_id: str, menstrual: str):
    """Registra el consentimiento de datos de salud sensibles del atleta.

    El consentimiento queda en la BD (auditable, viaja con el atleta a la
    plataforma multiusuario). Revocar detiene la captura futura; los datos
    ya almacenados pueden borrarse aparte si el atleta lo pide.
    """
    db = SessionLocal()
    try:
        athlete = db.query(Athlete).filter(Athlete.id == UUID(athlete_id)).first()
        if athlete is None:
            raise click.ClickException("atleta no encontrado")
        athlete.menstrual_tracking_consent = "granted" if menstrual == "grant" else "revoked"
        athlete.menstrual_consent_updated_at = datetime.now(timezone.utc)
        purgado = False
        if menstrual == "revoke":
            # minimizacion: al revocar se borra el snapshot almacenado en el cursor
            account = (
                db.query(AthleteSourceAccount)
                .filter(
                    AthleteSourceAccount.athlete_id == athlete.id,
                    AthleteSourceAccount.source == "garmin_connect",
                )
                .first()
            )
            if account is not None and (account.cursor_json or {}).get("menstrual_cycle"):
                cursor = dict(account.cursor_json or {})
                cursor.pop("menstrual_cycle", None)
                account.cursor_json = cursor
                purgado = True
        db.commit()
        estado = "otorgado" if menstrual == "grant" else "revocado"
        extra = "; snapshot almacenado eliminado" if purgado else ""
        click.echo(
            f"consentimiento de ciclo menstrual {estado} para {athlete.display_name}{extra}"
        )
    finally:
        db.close()


@cli.command("set-garmin-key-expiry")
@click.option("--athlete-id", required=True, help="UUID del atleta.")
@click.option("--expires-at", required=True, help="Fecha de vencimiento ISO (AAAA-MM-DD).")
def set_garmin_key_expiry(athlete_id: str, expires_at: str):
    """Registra la fecha de vencimiento de la Personal API key del atleta."""
    expires = date.fromisoformat(expires_at)
    db = SessionLocal()
    try:
        account = (
            db.query(AthleteSourceAccount)
            .filter(
                AthleteSourceAccount.athlete_id == UUID(athlete_id),
                AthleteSourceAccount.source == "garmin_connect",
            )
            .first()
        )
        if account is None:
            raise click.ClickException("cuenta garmin_connect no encontrada")
        cursor = dict(account.cursor_json or {})
        cursor["garmin_key_expires_at"] = expires.isoformat()
        account.cursor_json = cursor
        db.commit()
        click.echo(f"vencimiento registrado: {expires.isoformat()}")
    finally:
        db.close()


@cli.command("backfill-quality")
@click.option("--athlete-id", required=True, help="UUID del atleta.")
def backfill_quality(athlete_id: str):
    """Revalida streams normalizados existentes sin tocar archivos RAW."""
    db = SessionLocal()
    try:
        providers = {
            source: provider_cls()
            for source in SourceProviderRegistry.list_sources()
            if (provider_cls := SourceProviderRegistry.get(source)) is not None
        }
        summary = backfill_stream_quality(db, UUID(athlete_id), providers=providers)
        db.commit()
        click.echo(
            f"quality backfill: processed={summary.processed} changed={summary.changed} "
            f"corrected_hr={summary.corrected_hr} corrected_speed={summary.corrected_speed} "
            f"flagged={summary.flagged_activities} missing_files={summary.missing_files} "
            f"timezone_marked={summary.timezone_marked}"
        )
        for error in summary.errors[:10]:
            click.echo(f"  error: {error}", err=True)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@cli.command("dedupe-reviews")
@click.option("--status", default="pending", help="Estado a listar: pending/resolved/etc.")
@click.option("--limit", default=50, type=int)
def dedupe_reviews(status: str, limit: int):
    """Lista actividades que necesitan revisión de duplicados."""
    db = SessionLocal()
    try:
        rows = (
            db.query(DedupeReview, SourceActivity)
            .join(SourceActivity, SourceActivity.id == DedupeReview.source_activity_id)
            .filter(DedupeReview.status == status)
            .order_by(SourceActivity.start_time_utc.desc())
            .limit(limit)
            .all()
        )
        if not rows:
            click.echo(f"No hay revisiones con estado {status}.")
            return
        for review, sa in rows:
            day = sa.start_time_utc.date().isoformat() if sa.start_time_utc else "sin-fecha"
            score = f"{float(review.final_score):.3f}" if review.final_score is not None else "n/a"
            click.echo(
                f"{review.id} | {day} | {sa.source}:{sa.source_activity_id} | "
                f"score={score} | {review.reason}"
            )
    finally:
        db.close()


@cli.command()
@click.option(
    "--host",
    default="127.0.0.1",
    help="127.0.0.1 solo local; 0.0.0.0 expone en la red (sin autenticación).",
)
@click.option("--port", default=8000, type=int)
@click.option("--reload", is_flag=True)
def serve(host: str, port: int, reload: bool):
    """Run the FastAPI development server."""
    import uvicorn

    uvicorn.run("trailcoach.api.main:app", host=host, port=port, reload=reload)


def main():
    cli()


if __name__ == "__main__":
    main()
