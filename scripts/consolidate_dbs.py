"""Consolida las bases por-atleta en una central preservando UUIDs.

Estrategia:
1. Copia la primera BD como base (esquema ya migrado, alembic_version correcto).
2. Inserta las filas de las demas BD tabla por tabla. Los UUID son unicos
   globales asi que no hay colisiones; la unica tabla con duplicados semanticos
   es metric_capability (lookup source+metric), que se deduplica.
3. Fusiona los directorios raw/processed (content-addressed: mismo nombre =
   mismo contenido, se copian solo los faltantes).
4. NUNCA modifica las bases originales.

Uso:
    python scripts/consolidate_dbs.py
"""

import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SOURCES = [
    # (etiqueta, db, raw_root, processed_root) — la primera es la base
    ("fabian", ROOT / "data" / "trailcoach.db", ROOT / "data" / "raw", ROOT / "data" / "processed"),
    (
        "esteban",
        ROOT / "data" / "trailcoach_esteban.db",
        ROOT / "data" / "raw_esteban",
        ROOT / "data" / "processed_esteban",
    ),
    (
        "ale",
        ROOT / "data" / "trailcoach_ale.db",
        ROOT / "data" / "raw_ale",
        ROOT / "data" / "processed_ale",
    ),
]

CENTRAL_DB = ROOT / "data" / "trailcoach_central.db"
CENTRAL_RAW = ROOT / "data" / "raw_central"
CENTRAL_PROCESSED = ROOT / "data" / "processed_central"

SKIP_TABLES = {"alembic_version", "sqlite_sequence"}
DEDUPE_KEY = {"metric_capability": ("source", "metric")}


def tables_of(con: sqlite3.Connection) -> list[str]:
    return [
        r[0]
        for r in con.execute(
            "select name from sqlite_master where type='table' and name not like 'sqlite_%'"
        )
        if r[0] not in SKIP_TABLES
    ]


def columns_of(con: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in con.execute(f'PRAGMA table_info("{table}")')]


def merge_db(base: sqlite3.Connection, src_path: Path, label: str) -> dict[str, int]:
    """Inserta en base todas las filas de src que no existan. Devuelve conteos."""
    src = sqlite3.connect(src_path)
    src.execute("PRAGMA foreign_keys=OFF")
    stats: dict[str, int] = {}
    base.execute("PRAGMA foreign_keys=OFF")

    for table in tables_of(src):
        cols = columns_of(src, table)
        if not cols:
            continue
        collist = ",".join(f'"{c}"' for c in cols)
        rows = src.execute(f'select {collist} from "{table}"').fetchall()
        if not rows:
            continue

        dedupe = DEDUPE_KEY.get(table)
        existing_keys: set[tuple] = set()
        if dedupe:
            key_idx = [cols.index(k) for k in dedupe]
            for r in base.execute(f'select {collist} from "{table}"').fetchall():
                existing_keys.add(tuple(r[i] for i in key_idx))

        inserted = 0
        skipped = 0
        placeholders = ",".join("?" for _ in cols)
        for row in rows:
            if dedupe:
                key = tuple(row[i] for i in key_idx)
                if key in existing_keys:
                    skipped += 1
                    continue
                existing_keys.add(key)
            try:
                base.execute(f'insert into "{table}" ({collist}) values ({placeholders})', row)
                inserted += 1
            except sqlite3.IntegrityError as exc:
                skipped += 1
                print(f"  aviso {label}.{table}: fila omitida ({exc})")
        stats[table] = inserted
        if inserted or skipped:
            print(f"  {table}: +{inserted} filas ({skipped} omitidas)")

    base.commit()
    src.close()
    return stats


def merge_files(src_dir: Path, dst_dir: Path, label: str) -> int:
    """Copia archivos faltantes de src a dst (content-addressed)."""
    if not src_dir.exists():
        return 0
    copied = 0
    for path in src_dir.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(src_dir)
        target = dst_dir / rel
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        copied += 1
    print(f"  archivos {label}: +{copied}")
    return copied


def main() -> int:
    if CENTRAL_DB.exists():
        print(f"ERROR: {CENTRAL_DB} ya existe; borralo si quieres regenerarla")
        return 2

    base_label, base_db, base_raw, base_processed = SOURCES[0]
    print(f"copiando base desde {base_label} ({base_db.name})")
    shutil.copy2(base_db, CENTRAL_DB)

    con = sqlite3.connect(CENTRAL_DB)
    con.execute("PRAGMA foreign_keys=OFF")

    for label, db_path, _, _ in SOURCES[1:]:
        print(f"fusionando {label} ({db_path.name})")
        merge_db(con, db_path, label)
    con.close()

    print("fusionando archivos raw/processed")
    CENTRAL_RAW.mkdir(parents=True, exist_ok=True)
    CENTRAL_PROCESSED.mkdir(parents=True, exist_ok=True)
    for label, _, raw, processed in SOURCES:
        merge_files(raw, CENTRAL_RAW, f"raw {label}")
        merge_files(processed, CENTRAL_PROCESSED, f"processed {label}")

    # validacion
    print()
    print("=== validacion central ===")
    con = sqlite3.connect(CENTRAL_DB)
    for table in (
        "athlete",
        "activity",
        "source_activity",
        "wellness_daily",
        "daily_load",
        "raw_file",
        "metric_capability",
    ):
        n = con.execute(f'select count(*) from "{table}"').fetchone()[0]
        print(f"  {table}: {n}")
    esperado = {}
    for label, db_path, _, _ in SOURCES:
        src = sqlite3.connect(db_path)
        n = src.execute("select count(*) from activity").fetchone()[0]
        esperado[label] = n
        src.close()
    total_central = con.execute("select count(*) from activity").fetchone()[0]
    suma = sum(esperado.values())
    estado = 'OK' if total_central == suma else 'ERROR'
    print(f'  actividades: central={total_central} esperado={suma} -> {estado}')
    for r in con.execute("select id, display_name from athlete"):
        n = con.execute("select count(*) from activity where athlete_id=?", (r[0],)).fetchone()[0]
        print(f"  atleta {r[1]}: {n} actividades")
    con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
