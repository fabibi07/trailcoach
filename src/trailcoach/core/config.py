import os
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=os.environ.get("TRAILCOACH_ENV_FILE") or ".env",
        env_file_encoding="utf-8",
        # el env de la instancia central tambien declara las keys Garmin por
        # atleta (GARMIN_KEY_*), que no son campos del modelo — se leen con env_value()
        extra="ignore",
    )

    env: str = Field(default="development", alias="ENV")
    database_url: str = Field(
        default="postgresql+psycopg2://trailcoach:trailcoach@localhost:5432/trailcoach",
        alias="DATABASE_URL",
    )
    # Fallback a SQLite para desarrollo local rápido
    use_sqlite: bool = Field(default=False, alias="USE_SQLITE")
    sqlite_path: Path = Field(default=Path("data/trailcoach.db"), alias="SQLITE_PATH")

    raw_root: Path = Field(default=Path("data/raw"), alias="RAW_ROOT")
    processed_root: Path = Field(default=Path("data/processed"), alias="PROCESSED_ROOT")

    @property
    def raw_root_path(self) -> Path:
        return self.raw_root.expanduser().resolve()

    @property
    def processed_root_path(self) -> Path:
        return self.processed_root.expanduser().resolve()

    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    # Semanas sin renovación antes de avisar que un umbral puede estar obsoleto
    stale_threshold_weeks: int = Field(default=6, alias="STALE_THRESHOLD_WEEKS")

    encryption_key: bytes | None = Field(default=None, alias="ENCRYPTION_KEY")

    # API key personal de Garmin Connect; nunca se guarda en la base de datos
    garmin_personal_api_key: SecretStr | None = Field(default=None, alias="GARMIN_PERSONAL_API_KEY")

    # Coach IA: proveedor "openai", "anthropic" o "gemini"; las keys solo viven en .env
    ai_provider: str = Field(default="openai", alias="AI_PROVIDER")
    ai_model: str | None = Field(default=None, alias="AI_MODEL")
    openai_api_key: SecretStr | None = Field(default=None, alias="OPENAI_API_KEY")
    anthropic_api_key: SecretStr | None = Field(default=None, alias="ANTHROPIC_API_KEY")
    gemini_api_key: SecretStr | None = Field(default=None, alias="GEMINI_API_KEY")

    # Ciclo menstrual: dato de salud sensible, solo se ingiere con
    # consentimiento explicito de la atleta (opt-in por instancia).
    menstrual_tracking: bool = Field(default=False, alias="MENSTRUAL_TRACKING")

    # Modo solo-lectura para compartir el dashboard: bloquea escrituras en la API
    read_only: bool = Field(default=False, alias="READ_ONLY")

    @property
    def db_url(self) -> str:
        if self.use_sqlite:
            path = self.sqlite_path.expanduser()
            path.parent.mkdir(parents=True, exist_ok=True)
            return f"sqlite:///{path}"
        return self.database_url


settings = Settings()


def env_value(name: str) -> str | None:
    """Lee una variable del entorno del proceso o del archivo .env de la instancia.

    Las keys Garmin por atleta (GARMIN_KEY_*) no son campos del modelo Settings —
    viven solo en el archivo de entorno o en las variables del proceso. Las keys
    nunca se guardan en la base de datos.
    """
    import os as _os

    val = _os.environ.get(name)
    if val:
        return val
    env_file = _os.environ.get("TRAILCOACH_ENV_FILE") or ".env"
    try:
        with open(env_file, encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == name:
                    v = v.strip().strip('"').strip("'")
                    return v or None
    except OSError:
        pass
    return None
