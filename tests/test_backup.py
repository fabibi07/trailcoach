"""Tests del respaldo/restauración (P8)."""

from __future__ import annotations

import zipfile
from pathlib import Path

import scripts.backup as backup_mod
from scripts.backup import make_backup, restore_backup


def _populate_data(root: Path) -> None:
    data = root / "data"
    (data / "raw" / "x").mkdir(parents=True)
    (data / "trailcoach.db").write_bytes(b"sqlite-falso")
    (data / "raw" / "x" / "a.fit").write_bytes(b"fit")


def test_backup_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(backup_mod, "ROOT", tmp_path)
    monkeypatch.setattr(backup_mod, "DATA", tmp_path / "data")
    _populate_data(tmp_path)

    dest = make_backup(tmp_path / "bk")
    assert dest.exists()
    with zipfile.ZipFile(dest) as z:
        names = z.namelist()
    assert "data/trailcoach.db" in names
    assert "data/raw/x/a.fit" in names

    # modificar datos y restaurar debe recuperar el contenido original
    (tmp_path / "data" / "trailcoach.db").write_bytes(b"cambiado")
    restore_backup(dest, yes=True)
    assert (tmp_path / "data" / "trailcoach.db").read_bytes() == b"sqlite-falso"
    assert (tmp_path / "data" / "raw" / "x" / "a.fit").read_bytes() == b"fit"
    # la copia anterior queda en data.bak
    assert (tmp_path / "data.bak" / "trailcoach.db").read_bytes() == b"cambiado"


def test_restore_rejects_invalid_zip(tmp_path, monkeypatch):
    monkeypatch.setattr(backup_mod, "ROOT", tmp_path)
    monkeypatch.setattr(backup_mod, "DATA", tmp_path / "data")
    bad = tmp_path / "malo.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("otro/archivo.txt", "nada")
    try:
        restore_backup(bad, yes=True)
    except SystemExit as e:
        assert "no parece un respaldo" in str(e)
    else:
        raise AssertionError("debió rechazar el zip inválido")
