"""Monta una segunda instancia de TrailCoach para otro atleta en este PC.

Uso: python scripts/setup_second_athlete.py --nombre "Esteban" --key "GCDC_..." [--puerto 8001]

Crea datos completamente separados (BD, raw, procesados), crea el atleta,
hace la primera descarga de Garmin y deja instrucciones para arrancar.
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = ROOT / ".venv" / "Scripts" / "python.exe"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--nombre", required=True)
    ap.add_argument("--key", required=True, help="Garmin Personal API key del atleta")
    ap.add_argument("--puerto", type=int, default=8001)
    ap.add_argument("--sexo", default="M")
    args = ap.parse_args()

    slug = args.nombre.lower().strip().replace(" ", "_")
    env = dict(os.environ)
    env.update({
        "SQLITE_PATH": str(ROOT / "data" / f"trailcoach_{slug}.db"),
        "RAW_ROOT": str(ROOT / "data" / f"raw_{slug}"),
        "PROCESSED_ROOT": str(ROOT / "data" / f"processed_{slug}"),
        "GARMIN_PERSONAL_API_KEY": args.key,
        "USE_SQLITE": "true",
    })
    for d in [env["RAW_ROOT"], env["PROCESSED_ROOT"]]:
        Path(d).mkdir(parents=True, exist_ok=True)

    def run(cmd: list[str], desc: str) -> bool:
        print(f"--- {desc}")
        r = subprocess.run([str(VENV_PY), *cmd], cwd=ROOT, env=env)
        if r.returncode != 0:
            print(f"ERROR en {desc} (codigo {r.returncode})")
            return False
        return True

    if not run(["-m", "alembic", "upgrade", "head"], "migraciones"):
        sys.exit(1)
    if not run(["-m", "trailcoach.cli.main", "create-athlete",
                "--name", args.nombre, "--sex", args.sexo], "crear atleta"):
        print("(si ya existe, continua)")
    if not run(["-m", "trailcoach.cli.main", "ingest-garmin-connect"], "primera descarga Garmin"):
        sys.exit(1)

    print(f"""
LISTO. Para arrancar la instancia de {args.nombre} (puerto {args.puerto}):

  $env:SQLITE_PATH='{env['SQLITE_PATH']}'
  $env:RAW_ROOT='{env['RAW_ROOT']}'
  $env:PROCESSED_ROOT='{env['PROCESSED_ROOT']}'
  $env:GARMIN_PERSONAL_API_KEY='(su key)'
  .venv\\Scripts\\python.exe -m uvicorn trailcoach.api.main:app --host 0.0.0.0 --port {args.puerto}

O usa: scripts\\run_{slug}.bat  (se genera a continuacion)
""")

    bat = ROOT / "scripts" / f"run_{slug}.bat"
    bat.write_text(
        f"@echo off\r\ncd /d \"{ROOT}\"\r\n"
        f"set SQLITE_PATH={env['SQLITE_PATH']}\r\n"
        f"set RAW_ROOT={env['RAW_ROOT']}\r\n"
        f"set PROCESSED_ROOT={env['PROCESSED_ROOT']}\r\n"
        f"set GARMIN_PERSONAL_API_KEY={args.key}\r\n"
        f"set USE_SQLITE=true\r\n"
        f"\".venv\\Scripts\\python.exe\" -m uvicorn trailcoach.api.main:app --host 0.0.0.0 --port {args.puerto}\r\n",
        encoding="utf-8",
    )
    print(f"script de arranque creado: scripts/run_{slug}.bat")


if __name__ == "__main__":
    main()
