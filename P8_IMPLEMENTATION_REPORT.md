# P8 — Distribución local para compañeros (opción A)

## Alcance implementado

Cada compañero instala su propia copia local con **su propia key de Garmin**:
privacidad máxima, costo cero, sin compartir datos de salud.

### Componentes

- `scripts/install_windows.bat`: entorno virtual, dependencias, `.env` de ejemplo,
  migraciones y pasos siguientes. Verifica Python en PATH.
- `scripts/install_macos.sh`: equivalente para macOS (incluye ejemplo de cron).
- `scripts/backup.py` (multiplataforma): `backup` comprime `data/` completa
  (SQLite + RAW + parquet) en un zip fechado; `restore` lo restaura dejando la
  copia anterior en `data.bak` y rechazando zips que no sean respaldos.
- `docs/GUIA_COMPANEROS.md`: guía completa en español — requisitos, obtención de
  la key personal de Garmin, instalación, configuración inicial, sync diaria
  (Programador de tareas / cron), respaldo, actualización y problemas frecuentes.
- `.gitignore`: `backups/` excluida.

### Correcciones de consistencia

- Los instaladores generan la variable real `GARMIN_PERSONAL_API_KEY`
  (no un nombre inventado).

## Validación

- Respaldo real ejecutado en esta máquina: zip de 70 MB con toda la data.
- Tests de roundtrip: backup → modificar → restore recupera el contenido original
  y preserva `data.bak`; zip inválido es rechazado.
- `ruff`: OK · `pytest`: 8 passed en los tests de P7+P8 · suite completa 163+2.

## Lo que NO se puede verificar aquí

La instalación desde cero en una máquina limpia de Windows/macOS requiere un
equipo real de un compañero; la guía queda lista para esa primera prueba y para
iterar sobre cualquier paso que falle.
