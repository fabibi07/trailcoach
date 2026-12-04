@echo off
rem Instalador de TrailCoach para Windows ??? ejecutar dentro de la carpeta del repo.
rem Requisitos previos: Python 3.11+ instalado y en PATH (python --version debe responder).
setlocal
cd /d "%~dp0\.."

echo === TrailCoach: instalacion local ===
python --version >nul 2>&1
if errorlevel 1 (
  echo ERROR: no se encontro Python. Instala Python 3.11+ desde python.org marcando "Add to PATH".
  exit /b 1
)

if not exist .venv (
  echo Creando entorno virtual...
  python -m venv .venv
)

echo Instalando dependencias...
.venv\Scripts\python.exe -m pip install --quiet --upgrade pip
.venv\Scripts\python.exe -m pip install --quiet -e .
if errorlevel 1 (
  echo ERROR instalando dependencias.
  exit /b 1
)

if not exist .env (
  echo Creando .env de ejemplo. EDITALO con tu key de Garmin Personal API.
  echo GARMIN_PERSONAL_API_KEY=pon-aqui-tu-key> .env
)

echo Inicializando base de datos...
.venv\Scripts\python.exe -m alembic upgrade head
if errorlevel 1 (
  echo ERROR en migraciones.
  exit /b 1
)

echo.
echo === Instalacion lista ===
echo Pasos siguientes:
echo   1. Edita .env con tu key de la Garmin Personal API.
echo   2. Crea tu atleta:  .venv\Scripts\python.exe -m trailcoach.cli.main create-athlete
echo   3. Primera sincronizacion:  .venv\Scripts\python.exe -m trailcoach.cli.main ingest-garmin-connect
echo   4. Arranca el servidor:  .venv\Scripts\python.exe -m uvicorn trailcoach.api.main:app --host 127.0.0.1 --port 8000
echo   5. Abre http://127.0.0.1:8000 en tu navegador.
echo.
echo Para sincronizar a diario, crea una tarea programada que ejecute:
echo   .venv\Scripts\python.exe -m trailcoach.cli.main sync-daily
endlocal
