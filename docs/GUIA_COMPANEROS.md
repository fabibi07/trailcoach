# GuÃ­a de instalaciÃ³n para compaÃ±eros de trail

TrailCoach es una plataforma **personal y local**: cada persona instala su propia
copia en su computador, con su propia key de Garmin. Tus datos nunca salen de tu
mÃ¡quina salvo la descarga desde Garmin y, si lo activas, las consultas al coach IA.

## QuÃ© necesitas

1. **Un computador** Windows o macOS que uses con regularidad (el sync corre ahÃ­).
2. **Python 3.11 o superior**: desde [python.org](https://www.python.org/downloads/)
   (en Windows marca la casilla **"Add python.exe to PATH"** durante la instalaciÃ³n).
3. **Una key de la Garmin Personal API**: la solicita cada usuario para acceder a
   **sus propios datos** en <https://developer.garmin.com>. Es gratuita y personal:
   no compartas la tuya ni uses la de otro.
4. El cÃ³digo de TrailCoach: carpeta compartida o `git clone` del repo.

## InstalaciÃ³n

### Windows

```
cd ruta\a\trailcoach
scripts\install_windows.bat
```

### macOS

```
cd ruta/a/trailcoach
sh scripts/install_macos.sh
```

El instalador crea el entorno virtual, instala dependencias, crea un `.env` de
ejemplo e inicializa la base de datos.

## ConfiguraciÃ³n inicial (una sola vez)

1. **Edita `.env`** con un editor de texto y pon tu key de Garmin:
   ```
   GARMIN_PERSONAL_API_KEY=tu-key-real-aqui
   ```
2. **Crea tu atleta** (te pedirÃ¡ nombre, sexo y fecha de nacimiento):
   - Windows: `.venv\Scripts\python.exe -m trailcoach.cli.main create-athlete`
   - macOS: `.venv/bin/python -m trailcoach.cli.main create-athlete`
3. **Primera descarga** (puede tardar varios minutos segÃºn tu historial):
   - `... -m trailcoach.cli.main ingest-garmin-connect`
4. **Arranca el servidor**:
   - Windows: `.venv\Scripts\python.exe -m uvicorn trailcoach.api.main:app --host 127.0.0.1 --port 8000`
   - macOS: `.venv/bin/python -m uvicorn trailcoach.api.main:app --host 127.0.0.1 --port 8000`
5. Abre **http://127.0.0.1:8000** en tu navegador.

## SincronizaciÃ³n diaria

El comando `sync-daily` descarga actividades y bienestar nuevos y recalcula cargas:

- **Windows**: usa el Programador de tareas â€” acciÃ³n:
  `C:\ruta\a\trailcoach\.venv\Scripts\python.exe -m trailcoach.cli.main sync-daily`,
  desencadenador diario a la hora que prefieras, con la carpeta de inicio en el repo.
- **macOS**: entrada en `crontab -e`, por ejemplo a las 22:00:
  ```
  0 22 * * * cd /ruta/a/trailcoach && .venv/bin/python -m trailcoach.cli.main sync-daily >> logs/sync.log 2>&1
  ```

## Respaldo y restauraciÃ³n

```
python scripts/backup.py backup              # crea backups/trailcoach_backup_FECHA.zip
python scripts/backup.py restore --archivo backups/trailcoach_backup_FECHA.zip
```

El zip incluye la base de datos y todos los archivos originales: con Ã©l puedes
mover tu TrailCoach a otro computador sin volver a descargar nada. Haz un respaldo
antes de actualizar o de cambiar de mÃ¡quina.

## Actualizar a una versiÃ³n nueva

```
git pull
.venv\Scripts\python.exe -m pip install -e .     # o .venv/bin/python en macOS
.venv\Scripts\python.exe -m alembic upgrade head
```

Recomendado: respaldo antes de actualizar.

## Problemas frecuentes

- **`python` no se reconoce** (Windows): reinstala Python marcando "Add to PATH",
  o usa `py` en vez de `python`.
- **El navegador no abre el dashboard**: verifica que el servidor siga corriendo
  (la ventana/consola donde lo arrancaste no debe cerrarse) y usa exactamente
  `http://127.0.0.1:8000`.
- **No descarga actividades**: revisa que la key en `.env` sea correcta y no haya
  expirado; las keys de la Personal API se renuevan desde el portal de Garmin.
- **Privacidad**: el `.env` y la carpeta `data/` contienen tus datos de salud.
  No los compartas ni los subas a ningÃºn repositorio.
