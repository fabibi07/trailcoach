#!/bin/sh
# Instalador de TrailCoach para macOS ??? ejecutar dentro de la carpeta del repo:
#   sh scripts/install_macos.sh
# Requisito: Python 3.11+ (brew install python@3.12 o python.org).
set -e
cd "$(dirname "$0")/.."

echo "=== TrailCoach: instalacion local ==="
if ! command -v python3 >/dev/null 2>&1; then
  echo "ERROR: no se encontro python3. Instala Python 3.11+ (brew o python.org)."
  exit 1
fi

[ -d .venv ] || python3 -m venv .venv

echo "Instalando dependencias..."
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -e .

if [ ! -f .env ]; then
  echo "Creando .env de ejemplo. EDITALO con tu key de Garmin Personal API."
  printf 'GARMIN_PERSONAL_API_KEY=pon-aqui-tu-key\n' > .env
fi

echo "Inicializando base de datos..."
.venv/bin/python -m alembic upgrade head

cat <<'EOF'

=== Instalacion lista ===
Pasos siguientes:
  1. Edita .env con tu key de la Garmin Personal API.
  2. Crea tu atleta:  .venv/bin/python -m trailcoach.cli.main create-athlete
  3. Primera sincronizacion:  .venv/bin/python -m trailcoach.cli.main ingest-garmin-connect
  4. Arranca el servidor:  .venv/bin/python -m uvicorn trailcoach.api.main:app --host 127.0.0.1 --port 8000
  5. Abre http://127.0.0.1:8000 en tu navegador.

Para sincronizar a diario, agenda con cron o launchd:
  .venv/bin/python -m trailcoach.cli.main sync-daily
EOF
