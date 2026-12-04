"""Respaldo y restauración de los datos de TrailCoach (multiplataforma).

Uso:
    python scripts/backup.py backup  [--out carpeta_destino]
    python scripts/backup.py restore --archivo respaldo.zip

El respaldo es un zip con la base SQLite y los RAW/parquet: alcanza para
reconstruir todo en otra máquina sin volver a descargar de Garmin.
"""

from __future__ import annotations

import argparse
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def make_backup(out_dir: Path) -> Path:
    """Comprime data/ en un zip fechado y devuelve la ruta del archivo."""
    if not DATA.exists():
        raise SystemExit("No existe data/: nada que respaldar.")
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = out_dir / f"trailcoach_backup_{stamp}.zip"
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(DATA.rglob("*")):
            if path.is_file():
                z.write(path, path.relative_to(ROOT))
    return dest


def restore_backup(archive: Path, *, yes: bool = False) -> None:
    """Restaura un respaldo sobre data/ (la carpeta actual queda como data.bak)."""
    if not archive.exists():
        raise SystemExit(f"No existe el archivo: {archive}")
    with zipfile.ZipFile(archive) as z:
        names = z.namelist()
        if not any(n.startswith("data/") for n in names):
            raise SystemExit("El zip no contiene una carpeta data/: no parece un respaldo válido.")
        if not yes:
            print("Esto reemplazará data/ actual (quedará copia en data.bak).")
            if input("¿Continuar? [s/N] ").strip().lower() != "s":
                print("Cancelado.")
                return
        if DATA.exists():
            old = ROOT / "data.bak"
            if old.exists():
                shutil.rmtree(old)
            DATA.rename(old)
        DATA.mkdir(parents=True, exist_ok=True)
        z.extractall(ROOT)
    print(f"Restaurado desde {archive}.")
    print("La copia anterior quedó en data.bak (bórrala cuando verifiques).")


def main() -> None:
    parser = argparse.ArgumentParser(description="Respaldo de TrailCoach")
    parser.add_argument("action", choices=["backup", "restore"])
    parser.add_argument("--out", type=Path, default=ROOT / "backups")
    parser.add_argument("--archivo", type=Path)
    parser.add_argument("--yes", action="store_true", help="no preguntar confirmación")
    args = parser.parse_args()

    if args.action == "backup":
        dest = make_backup(args.out)
        size_mb = dest.stat().st_size / 1e6
        print(f"Respaldo creado: {dest} ({size_mb:.1f} MB)")
    else:
        if not args.archivo:
            raise SystemExit("restore requiere --archivo respaldo.zip")
        restore_backup(args.archivo, yes=args.yes)


if __name__ == "__main__":
    main()
