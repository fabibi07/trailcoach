"""Monta una segunda instancia de TrailCoach para otro atleta en este PC.

Uso recomendado: python scripts/setup_second_athlete.py --nombre "Esteban"
La key se lee de data/trailcoach_esteban.env si existe; si no, se pedirá sin
mostrarla en pantalla. También puede pasarse con --key, pero esa forma puede
quedar en el historial de PowerShell.
"""
import argparse
import getpass
import os
import re
import sqlite3
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from uuid import UUID

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = ROOT / ".venv" / "Scripts" / "python.exe"

SECRET_ENV_VARS = (
    "GARMIN_PERSONAL_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
)


@dataclass(frozen=True)
class InstancePaths:
    db: Path
    raw: Path
    processed: Path
    env_file: Path


@dataclass(frozen=True)
class ActivityRange:
    start: date
    end: date
    count: int


def slugify(nombre: str) -> str:
    normalized = unicodedata.normalize("NFKD", nombre.strip().lower())
    ascii_text = "".join(c for c in normalized if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_text).strip("_")
    if not slug:
        raise ValueError("el nombre no produce un identificador válido")
    return slug


def instance_paths(root: Path, slug: str) -> InstancePaths:
    return InstancePaths(
        db=root / "data" / f"trailcoach_{slug}.db",
        raw=root / "data" / f"raw_{slug}",
        processed=root / "data" / f"processed_{slug}",
        env_file=root / "data" / f"trailcoach_{slug}.env",
    )


def sqlite_url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


def fetch_activity_range(garmin_key: str) -> ActivityRange | None:
    from trailcoach.sources.garmin_connect_client import GarminConnectClient

    client = GarminConnectClient(garmin_key)
    items = list(client.iter_activities())
    days = []
    for item in items:
        try:
            days.append(date.fromisoformat(str(item.get("startTimeLocal"))[:10]))
        except ValueError:
            continue
    if not days:
        return None
    return ActivityRange(start=min(days), end=max(days), count=len(items))


def date_chunks(start: date, end: date, days: int) -> list[tuple[date, date]]:
    if days < 1:
        raise ValueError("chunk-days debe ser al menos 1")
    chunks = []
    current = start
    while current <= end:
        chunk_end = min(end, current + timedelta(days=days - 1))
        chunks.append((current, chunk_end))
        current = chunk_end + timedelta(days=1)
    return chunks


def build_child_env(base_env: dict[str, str], paths: InstancePaths) -> dict[str, str]:
    env = dict(base_env)
    for name in SECRET_ENV_VARS:
        env.pop(name, None)
    env.update(
        {
            "SQLITE_PATH": str(paths.db),
            "RAW_ROOT": str(paths.raw),
            "PROCESSED_ROOT": str(paths.processed),
            "DATABASE_URL": sqlite_url(paths.db),
            "TRAILCOACH_ENV_FILE": str(paths.env_file),
            "USE_SQLITE": "true",
        }
    )
    return env


def dotenv_quote(value: str) -> str:
    if not value or "\n" in value or "\r" in value:
        raise ValueError("la key está vacía o contiene saltos de línea")
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def write_instance_env(path: Path, garmin_key: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    key_line = f"GARMIN_PERSONAL_API_KEY={dotenv_quote(garmin_key)}"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    for index, line in enumerate(lines):
        if line.strip().startswith("GARMIN_PERSONAL_API_KEY="):
            lines[index] = key_line
            break
    else:
        lines.insert(0, key_line)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def launcher_text(root: Path, paths: InstancePaths, puerto: int) -> str:
    python_exe = root / ".venv" / "Scripts" / "python.exe"
    lines = [
        "@echo off",
        f'cd /d "{root}"',
        f'set "SQLITE_PATH={paths.db}"',
        f'set "RAW_ROOT={paths.raw}"',
        f'set "PROCESSED_ROOT={paths.processed}"',
        f'set "DATABASE_URL={sqlite_url(paths.db)}"',
        f'set "TRAILCOACH_ENV_FILE={paths.env_file}"',
        'set "USE_SQLITE=true"',
    ]
    lines.extend(f'set "{name}="' for name in SECRET_ENV_VARS)
    lines.append(
        f'"{python_exe}" -m uvicorn trailcoach.api.main:app --host 0.0.0.0 --port {puerto}'
    )
    return "\n".join(lines) + "\n"


def sync_script_text(root: Path, paths: InstancePaths, athlete_id: str, slug: str) -> str:
    python_exe = root / ".venv" / "Scripts" / "python.exe"
    log_file = f"logs\\sync_{slug}.log"
    lines = [
        "@echo off",
        f'cd /d "{root}"',
        "if not exist logs mkdir logs",
        'set "PYTHONIOENCODING=utf-8"',
        f'set "SQLITE_PATH={paths.db}"',
        f'set "RAW_ROOT={paths.raw}"',
        f'set "PROCESSED_ROOT={paths.processed}"',
        f'set "DATABASE_URL={sqlite_url(paths.db)}"',
        f'set "TRAILCOACH_ENV_FILE={paths.env_file}"',
        'set "USE_SQLITE=true"',
    ]
    lines.extend(f'set "{name}="' for name in SECRET_ENV_VARS)
    lines.extend(
        [
            f"echo ==== %date% %time% ==== >> {log_file}",
            f'"{python_exe}" -m trailcoach.cli.main sync-daily --athlete-id {athlete_id} '
            f">> {log_file} 2>&1",
            f"echo exit=%errorlevel% >> {log_file}",
        ]
    )
    return "\n".join(lines) + "\n"


def canonical_uuid(raw: object) -> str:
    return str(UUID(str(raw)))


def find_athlete(db_path: Path, nombre: str) -> str | None:
    if not db_path.exists():
        return None
    con = sqlite3.connect(db_path)
    try:
        rows = con.execute("SELECT id, display_name FROM athlete").fetchall()
    finally:
        con.close()
    if not rows:
        return None
    exact = [row for row in rows if row[1] == nombre]
    if len(exact) == 1:
        return canonical_uuid(exact[0][0])
    if len(exact) > 1:
        raise RuntimeError(f"hay varios atletas llamados {nombre!r} en la base de la instancia")
    if len(rows) == 1:
        return canonical_uuid(rows[0][0])
    raise RuntimeError(
        "la base de la instancia tiene varios atletas y ninguno coincide exactamente "
        f"con {nombre!r}; revisa la instancia antes de continuar"
    )


def validation_summary(db_path: Path, athlete_id: str) -> dict[str, int]:
    athlete_hex = UUID(athlete_id).hex
    con = sqlite3.connect(db_path)
    try:
        def count(sql: str) -> int:
            return int(con.execute(sql, (athlete_hex,)).fetchone()[0])

        return {
            "activities": count("SELECT COUNT(*) FROM activity WHERE athlete_id=?"),
            "wellness_days": count("SELECT COUNT(*) FROM wellness_daily WHERE athlete_id=?"),
            "sleep_days": count(
                "SELECT COUNT(*) FROM wellness_daily WHERE athlete_id=? "
                "AND (sleep_duration_s IS NOT NULL OR sleep_score IS NOT NULL)"
            ),
            "hrv_days": count(
                "SELECT COUNT(*) FROM wellness_daily WHERE athlete_id=? "
                "AND (hrv_ms IS NOT NULL OR hrv_status IS NOT NULL)"
            ),
        }
    finally:
        con.close()


def validate_key(key: str) -> str:
    key = key.strip()
    if not key:
        raise ValueError("la key de Garmin no puede estar vacía")
    if "\n" in key or "\r" in key:
        raise ValueError("la key de Garmin no puede contener saltos de línea")
    return key


def resolve_key(args: argparse.Namespace, default_key_file: Path) -> str:
    if args.key:
        return validate_key(args.key)

    key_file = Path(args.key_file) if args.key_file else default_key_file
    if key_file.exists():
        values = dotenv_values(key_file)
        key = values.get("GARMIN_PERSONAL_API_KEY")
        if key:
            print(f"--- usando key guardada en {key_file}")
            return validate_key(str(key))
        raise ValueError(f"{key_file} existe pero no contiene GARMIN_PERSONAL_API_KEY")
    if args.key_file:
        raise ValueError(f"no existe el archivo de key indicado: {key_file}")

    return validate_key(
        getpass.getpass("Pega la Garmin Personal API key del atleta y pulsa Enter: ")
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--nombre", required=True)
    ap.add_argument(
        "--key",
        default=None,
        help=(
            "Garmin Personal API key del atleta; si se omite se lee del archivo local "
            "o se pide sin mostrarla"
        ),
    )
    ap.add_argument(
        "--key-file",
        default=None,
        help=(
            "archivo .env local con GARMIN_PERSONAL_API_KEY; "
            "por defecto data/trailcoach_<nombre>.env"
        ),
    )
    ap.add_argument("--puerto", type=int, default=8001)
    ap.add_argument("--sexo", choices=["M", "F"], default="M")
    ap.add_argument(
        "--chunk-days",
        type=int,
        default=180,
        help="días por lote de descarga inicial; 0 desactiva el troceado",
    )
    args = ap.parse_args()

    try:
        slug = slugify(args.nombre)
    except ValueError as exc:
        print(f"ERROR: {exc}")
        sys.exit(2)

    if args.chunk_days < 0:
        print("ERROR: chunk-days no puede ser negativo")
        sys.exit(2)

    paths = instance_paths(ROOT, slug)
    try:
        garmin_key = resolve_key(args, paths.env_file)
    except ValueError as exc:
        print(f"ERROR: {exc}")
        sys.exit(2)

    activity_range = None
    if args.chunk_days:
        print("--- consultando historial de Garmin para trocear la descarga")
        try:
            activity_range = fetch_activity_range(garmin_key)
        except Exception as exc:
            print(f"ERROR consultando Garmin: {exc}")
            sys.exit(1)
        if activity_range is not None:
            chunks = date_chunks(activity_range.start, activity_range.end, args.chunk_days)
            print(
                f"--- historial: {activity_range.count} actividades, "
                f"{activity_range.start} a {activity_range.end}, {len(chunks)} lotes"
            )

    for directory in [paths.raw, paths.processed]:
        directory.mkdir(parents=True, exist_ok=True)
    write_instance_env(paths.env_file, garmin_key)
    env = build_child_env(os.environ, paths)

    def run(cmd: list[str], desc: str) -> bool:
        print(f"--- {desc}", flush=True)
        result = subprocess.run([str(VENV_PY), *cmd], cwd=ROOT, env=env)
        if result.returncode != 0:
            print(f"ERROR en {desc} (codigo {result.returncode})")
            return False
        return True

    bat = ROOT / "scripts" / f"run_{slug}.bat"
    bat.write_text(launcher_text(ROOT, paths, args.puerto), encoding="utf-8")

    if not run(["-m", "alembic", "upgrade", "head"], "migraciones"):
        sys.exit(1)

    try:
        athlete_id = find_athlete(paths.db, args.nombre)
    except RuntimeError as exc:
        print(f"ERROR: {exc}")
        sys.exit(1)

    if athlete_id is None:
        if not run(
            [
                "-m",
                "trailcoach.cli.main",
                "create-athlete",
                "--name",
                args.nombre,
                "--sex",
                args.sexo,
            ],
            "crear atleta",
        ):
            sys.exit(1)
        try:
            athlete_id = find_athlete(paths.db, args.nombre)
        except RuntimeError as exc:
            print(f"ERROR: {exc}")
            sys.exit(1)
        if athlete_id is None:
            print("ERROR: no se pudo confirmar el atleta recién creado")
            sys.exit(1)
    else:
        print(f"--- reutilizando atleta existente {athlete_id}")

    sync_bat = ROOT / "scripts" / f"sync_{slug}.bat"
    sync_bat.write_text(sync_script_text(ROOT, paths, athlete_id, slug), encoding="utf-8")

    ingest_steps = []
    if activity_range is not None and args.chunk_days:
        chunks = date_chunks(activity_range.start, activity_range.end, args.chunk_days)
        for index, (chunk_start, chunk_end) in enumerate(chunks, start=1):
            ingest_steps.append(
                (
                    [
                        "-m",
                        "trailcoach.cli.main",
                        "ingest-garmin-connect",
                        "--athlete-id",
                        athlete_id,
                        "--from-date",
                        chunk_start.isoformat(),
                        "--to-date",
                        chunk_end.isoformat(),
                    ],
                    f"descarga Garmin {index}/{len(chunks)} ({chunk_start} a {chunk_end})",
                )
            )
    else:
        ingest_steps.append(
            (
                [
                    "-m",
                    "trailcoach.cli.main",
                    "ingest-garmin-connect",
                    "--athlete-id",
                    athlete_id,
                ],
                "primera descarga Garmin",
            )
        )

    # La Personal API key vence por defecto al año de creada; se registra
    # hoy+365 como aproximación para que el sync avise antes de que expire.
    key_expiry = (date.today() + timedelta(days=365)).isoformat()
    steps = [
        *ingest_steps,
        (
            [
                "-m",
                "trailcoach.cli.main",
                "set-garmin-key-expiry",
                "--athlete-id",
                athlete_id,
                "--expires-at",
                key_expiry,
            ],
            "registro de vencimiento de key Garmin",
        ),
        (
            [
                "-m",
                "trailcoach.cli.main",
                "estimate-thresholds",
                "--athlete-id",
                athlete_id,
                "--apply",
            ],
            "estimación inicial de umbrales",
        ),
        (
            [
                "-m",
                "trailcoach.cli.main",
                "recalculate",
                "--athlete-id",
                athlete_id,
            ],
            "cálculo inicial de cargas",
        ),
    ]
    for cmd, desc in steps:
        if not run(cmd, desc):
            sys.exit(1)

    summary = validation_summary(paths.db, athlete_id)
    print(
        "VALIDACION BD: "
        f"actividades={summary['activities']} "
        f"dias_bienestar={summary['wellness_days']} "
        f"dias_sueno={summary['sleep_days']} "
        f"dias_hrv={summary['hrv_days']}"
    )
    print(f"""
LISTO. Instancia de {args.nombre} preparada.

Atleta: {athlete_id}
BD: {paths.db}
RAW: {paths.raw}
Procesados: {paths.processed}
Entorno local: {paths.env_file}
Arranque: scripts\\run_{slug}.bat
Sync manual/programado: scripts\\sync_{slug}.bat
URL: http://127.0.0.1:{args.puerto}

La key de Garmin no está en el .bat ni se imprime en consola; solo está en el
archivo local ignorado por git indicado arriba. El coach IA de esta instancia
queda sin key propia hasta que decidas si copias la configuración de Gemini a
ese archivo de entorno.
""")


if __name__ == "__main__":
    main()
