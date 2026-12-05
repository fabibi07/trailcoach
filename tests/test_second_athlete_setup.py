import os
import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

from dotenv import dotenv_values

import scripts.setup_second_athlete as second_athlete_setup
from scripts.setup_second_athlete import (
    ActivityRange,
    build_child_env,
    date_chunks,
    find_athlete,
    instance_paths,
    launcher_text,
    resolve_key,
    slugify,
    sync_script_text,
    validation_summary,
    write_instance_env,
)


def test_slugify_normalizes_spaces_and_accents():
    assert slugify("Esteban") == "esteban"
    assert slugify("  José María  ") == "jose_maria"


def test_date_chunks_are_consecutive_and_non_overlapping():
    assert date_chunks(date(2026, 1, 1), date(2026, 1, 10), 4) == [
        (date(2026, 1, 1), date(2026, 1, 4)),
        (date(2026, 1, 5), date(2026, 1, 8)),
        (date(2026, 1, 9), date(2026, 1, 10)),
    ]


def test_child_env_is_isolated_and_scrubs_inherited_secret(tmp_path):
    paths = instance_paths(tmp_path, "esteban")
    env = build_child_env(
        {
            "GARMIN_PERSONAL_API_KEY": "key-de-otra-instancia",
            "GEMINI_API_KEY": "gemini-de-otra-instancia",
            "DATABASE_URL": "postgresql://incorrecta",
        },
        paths,
    )

    assert "GARMIN_PERSONAL_API_KEY" not in env
    assert "GEMINI_API_KEY" not in env
    assert env["SQLITE_PATH"] == str(paths.db)
    assert env["RAW_ROOT"] == str(paths.raw)
    assert env["PROCESSED_ROOT"] == str(paths.processed)
    assert env["TRAILCOACH_ENV_FILE"] == str(paths.env_file)
    assert env["DATABASE_URL"].startswith("sqlite:///")
    assert "postgresql" not in env["DATABASE_URL"]


def test_instance_env_roundtrip_without_exposing_key_in_launcher(tmp_path):
    paths = instance_paths(tmp_path, "esteban")
    secret = "GCDC_test-secret_123"
    write_instance_env(paths.env_file, secret)

    assert dotenv_values(paths.env_file)["GARMIN_PERSONAL_API_KEY"] == secret

    launcher = launcher_text(tmp_path, paths, 8001)
    assert secret not in launcher
    assert str(paths.env_file) in launcher
    assert 'set "GARMIN_PERSONAL_API_KEY="' in launcher
    assert "--port 8001" in launcher


def test_sync_script_is_isolated_and_uses_instance_athlete(tmp_path):
    paths = instance_paths(tmp_path, "esteban")
    athlete_id = "12345678-1234-5678-1234-567812345678"

    script = sync_script_text(tmp_path, paths, athlete_id, "esteban")

    assert 'set "GARMIN_PERSONAL_API_KEY="' in script
    assert str(paths.env_file) in script
    assert str(paths.db) in script
    assert f"sync-daily --athlete-id {athlete_id}" in script
    assert "logs\\sync_esteban.log" in script


def test_write_instance_env_preserves_other_local_settings(tmp_path):
    env_file = tmp_path / "instance.env"
    env_file.write_text("AI_PROVIDER=gemini\nGEMINI_API_KEY=otra-local\n", encoding="utf-8")

    write_instance_env(env_file, "GCDC_new_key")

    values = dotenv_values(env_file)
    assert values["GARMIN_PERSONAL_API_KEY"] == "GCDC_new_key"
    assert values["AI_PROVIDER"] == "gemini"
    assert values["GEMINI_API_KEY"] == "otra-local"


def test_resolve_key_reads_default_env_file(tmp_path):
    env_file = tmp_path / "instance.env"
    write_instance_env(env_file, "GCDC_file_key")
    args = SimpleNamespace(key=None, key_file=None)

    assert resolve_key(args, env_file) == "GCDC_file_key"


def test_child_process_reads_instance_env_file(tmp_path):
    paths = instance_paths(tmp_path, "esteban")
    secret = "GCDC_test-secret_123"
    write_instance_env(paths.env_file, secret)
    env = build_child_env(
        {**os.environ, "GARMIN_PERSONAL_API_KEY": "key-de-otra-instancia"},
        paths,
    )
    project_root = Path(__file__).resolve().parent.parent
    env["PYTHONPATH"] = str(project_root / "src")

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from trailcoach.core.config import settings; "
            "print(settings.garmin_personal_api_key.get_secret_value())",
        ],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == secret


def test_find_athlete_accepts_sqlalchemy_hex_uuid(tmp_path):
    db_path = tmp_path / "instance.db"
    athlete_id = UUID("12345678-1234-5678-1234-567812345678")
    con = sqlite3.connect(db_path)
    try:
        con.execute("CREATE TABLE athlete (id TEXT PRIMARY KEY, display_name TEXT)")
        con.execute("INSERT INTO athlete VALUES (?, ?)", (athlete_id.hex, "Esteban"))
        con.commit()
    finally:
        con.close()

    assert find_athlete(db_path, "Esteban") == str(athlete_id)


def test_validation_summary_counts_sleep_and_hrv_days(tmp_path):
    db_path = tmp_path / "instance.db"
    athlete_id = UUID("12345678-1234-5678-1234-567812345678")
    con = sqlite3.connect(db_path)
    try:
        con.execute("CREATE TABLE activity (athlete_id TEXT)")
        con.execute(
            "CREATE TABLE wellness_daily ("
            "athlete_id TEXT, date TEXT, sleep_duration_s REAL, sleep_score INTEGER, "
            "hrv_ms REAL, hrv_status TEXT)"
        )
        con.execute("INSERT INTO activity VALUES (?)", (athlete_id.hex,))
        con.execute(
            "INSERT INTO wellness_daily VALUES (?, ?, ?, ?, ?, ?)",
            (athlete_id.hex, "2026-12-01", 25000.0, 80, None, None),
        )
        con.execute(
            "INSERT INTO wellness_daily VALUES (?, ?, ?, ?, ?, ?)",
            (athlete_id.hex, "2026-12-02", None, None, 45.0, "balanced"),
        )
        con.commit()
    finally:
        con.close()

    assert validation_summary(db_path, str(athlete_id)) == {
        "activities": 1,
        "wellness_days": 2,
        "sleep_days": 1,
        "hrv_days": 1,
    }


def test_main_builds_isolated_instance_and_passes_athlete_id(tmp_path, monkeypatch):
    secret = "GCDC_test-secret_123"
    athlete_id = UUID("12345678-1234-5678-1234-567812345678")
    (tmp_path / "scripts").mkdir()
    write_instance_env(tmp_path / "data" / "trailcoach_esteban.env", secret)
    monkeypatch.setattr(second_athlete_setup, "ROOT", tmp_path)
    monkeypatch.setattr(
        second_athlete_setup,
        "VENV_PY",
        tmp_path / ".venv" / "Scripts" / "python.exe",
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["setup_second_athlete.py", "--nombre", "Esteban", "--chunk-days", "4"],
    )
    monkeypatch.setattr(
        second_athlete_setup,
        "fetch_activity_range",
        lambda key: ActivityRange(date(2026, 1, 1), date(2026, 1, 10), 2),
    )
    calls: list[list[str]] = []
    envs: list[dict[str, str]] = []

    def fake_run(cmd, cwd, env):
        calls.append(cmd)
        envs.append(env)
        db_path = Path(env["SQLITE_PATH"])
        con = sqlite3.connect(db_path)
        try:
            if cmd[1:3] == ["-m", "alembic"]:
                con.execute(
                    "CREATE TABLE athlete (id TEXT PRIMARY KEY, display_name TEXT, sex TEXT)"
                )
                con.execute("CREATE TABLE activity (athlete_id TEXT)")
                con.execute(
                    "CREATE TABLE wellness_daily ("
                    "athlete_id TEXT, date TEXT, sleep_duration_s REAL, sleep_score INTEGER, "
                    "hrv_ms REAL, hrv_status TEXT)"
                )
            elif "create-athlete" in cmd:
                name = cmd[cmd.index("--name") + 1]
                sex = cmd[cmd.index("--sex") + 1]
                con.execute(
                    "INSERT INTO athlete VALUES (?, ?, ?)",
                    (athlete_id.hex, name, sex),
                )
            con.commit()
        finally:
            con.close()
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    second_athlete_setup.main()

    ingest_cmds = [cmd for cmd in calls if "ingest-garmin-connect" in cmd]
    assert len(ingest_cmds) == 3
    for ingest_cmd in ingest_cmds:
        assert ingest_cmd[ingest_cmd.index("--athlete-id") + 1] == str(athlete_id)
        assert "--from-date" in ingest_cmd
        assert "--to-date" in ingest_cmd
    assert ingest_cmds[0][ingest_cmds[0].index("--from-date") + 1] == "2026-01-01"
    assert ingest_cmds[-1][ingest_cmds[-1].index("--to-date") + 1] == "2026-01-10"
    assert any("estimate-thresholds" in cmd for cmd in calls)
    assert any("recalculate" in cmd for cmd in calls)
    assert all("GARMIN_PERSONAL_API_KEY" not in env for env in envs)
    assert all(env["TRAILCOACH_ENV_FILE"].endswith("trailcoach_esteban.env") for env in envs)
    assert secret not in (tmp_path / "scripts" / "run_esteban.bat").read_text(encoding="utf-8")
    sync_script = (tmp_path / "scripts" / "sync_esteban.bat").read_text(encoding="utf-8")
    assert secret not in sync_script
    assert f"sync-daily --athlete-id {athlete_id}" in sync_script
    assert dotenv_values(tmp_path / "data" / "trailcoach_esteban.env")[
        "GARMIN_PERSONAL_API_KEY"
    ] == secret
