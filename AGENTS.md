# TrailCoach — guía para agentes

## Verificación

- Tests: `.venv\Scripts\python.exe -m pytest tests/ -q` (199+ al 2026-12-06)
- Lint: `.venv\Scripts\python.exe -m ruff check src tests scripts`
- Tipos: `.venv\Scripts\python.exe -m mypy src\trailcoach`
- Migraciones: `.venv\Scripts\python.exe -m alembic upgrade head` (requiere env `DATABASE_URL`, `SQLITE_PATH`, `USE_SQLITE=true`); SQLite exige batch mode para ALTER de constraints.
- `logs/` está ignorado en git: scripts de diagnóstico van ahí, nunca se commitean.

## Instancias activas (rama `devin/p0-architecture`)

| Atleta | Puerto | BD | Athlete ID |
|---|---|---|---|
| Fabian | 8000 | data/trailcoach.db | (ver BD) |
| Esteban | 8001 | data/trailcoach_esteban.db | 0d95259a-65fd-43b4-9bb9-60d167bc34e6 |
| Ale | 8002 | data/trailcoach_ale.db | dd0bd74e-1c3b-4cb8-bad7-bb3f0d9bafad |
| **Central** | **8003** | data/trailcoach_central.db | multiatleta (selector en UI) |

- Onboarding nuevo atleta: `scripts/setup_second_athlete.py` (registra vencimiento de key automáticamente, hoy+365).
- Sync diario: `scripts/sync_<slug>.bat` (tareas programadas 22:00/22:15/22:30).
- Las keys Garmin están solo en `data/trailcoach_<slug>.env` — nunca copiarlas ni imprimirlas. Ojo: los valores pueden venir entre comillas dobles en el archivo.

## Estado de la migración multiusuario (al 2026-12-06)

Completado:
- **Fase A**: seeding de umbrales desde zonas FC del dispositivo vía API (`/biometric-service/heartRateZones/v2`, capturado en cada sync a `cursor_json["device_hr_zones"]`); fallback `device_settings` en estimación; tracking de vencimiento de keys (`set-garmin-key-expiry`, aviso en sync-daily 14 días antes). Ale pasó de 197 actividades sin carga a 1.
- **Fase B1**: modelos `User`, `CoachAthleteAccess`, `SyncJob` + columnas `athlete.user_id/status/onboarding_status` (migración `b1a2c3d4e5f6` aplicada a las 3 BD).

Pendiente (orden recomendado):
- ~~**B2**~~ **HECHO**: `scripts/consolidate_dbs.py` genera `data/trailcoach_central.db` (+`raw_central`/`processed_central`) fusionando las 3 BD — validado 1625/1625 actividades, FKs íntegras. Los UUID se preservan; `metric_capability` se deduplica por (source, metric). **Las instancias siguen usando sus BD propias**: la central aún no la lee nadie hasta B4.
- **B3**: login Google OIDC (Authlib), sesiones firmadas, autorización por endpoint. Hoy NO hay auth: no exponer la app fuera de localhost/tailnet.
- ~~**B4**~~ **HECHO (lite)**: resolucion de atleta por request — middleware `athlete_context_middleware` en `api/main.py` lee `?athlete_id=` y lo deja en contextvar (`api/context.py`); `resolve_athlete(db)` lo usan todos los endpoints sin cambiar firmas; fallback = primer atleta por `created_at` (compatibilidad instancias monoatleta y tests). Endpoints de listado filtran por `athlete_id` (activities, weekly-volume, pmc — antes mezclaban atletas en la central). `/v1/athletes` lista para el selector del frontend (dropdown junto al titulo, localStorage `trailcoach_athlete_id`, se oculta si hay 1 solo atleta; `fetchJson` agrega el parametro automaticamente a todo `/v1/`). Validado en central: 319/984/322 actividades exactas por atleta, cero solapamiento. Tests: `test_athlete_resolution.py`. **Pendiente B4-full: endpoints de detalle por UUID no verifican pertenencia al atleta (aceptable pre-auth; cerrar en B3). El servidor central arranca con `scripts/run_central.bat` (ignorado en git, como los demas run_*); el sync NO corre en central todavia (B6).**
- ~~**B5**~~ **HECHO (lite)**: `/v1/coach/overview` devuelve por atleta readiness/CTL/ATL/TSB/ACWR/carga y km 7d/lesiones activas/nº de avisos (reutiliza `athlete_state_data`, coerciona Numeric a float). Frontend: pestana **Equipo** (visible solo en modo multiatleta) con tabla resumen; click en fila cambia el selector a ese atleta. **Privacidad: el ciclo menstrual NO se expone en la vista de entrenador** — compartirlo es alcance de consentimiento separado pendiente de auth. Validado en central: 3 atletas con datos coherentes y aislados. Pendiente B5-full: carreras por atleta en la vista, cache del resumen (hoy recalcula todo por atleta — bien para 3, pesado para 20).
- ~~**B6-lite**: worker central de sync~~ **HECHO (2026-12-07)**: comando `sync-central` itera todos los atletas con cuenta garmin en la BD central — aislamiento por atleta (un fallo no detiene a los demas), 1 reintento con backoff 60s, respiro 2s entre atletas. Keys resueltas por atleta via `auth_json["key_env"]` -> variables `GARMIN_KEY_*` en el env central (nunca en BD; pydantic con `extra="ignore"` porque el env declara vars que no son campos). **Cursores: se derivan del contenido real de la central (max fecha local menos solape de 2 dias), NUNCA se copian frescos de las instancias — copiarlos dejaria hueco permanente entre la consolidacion y el cutover.** La deduplicacion absorbe el solape del borde. Validado end-to-end: 3 atletas sync ok en central, Esteban importo 3 actividades faltantes (5-7 dic) sin duplicados, ciclo menstrual de Ale capturado en central. Tarea unica "TrailCoach sync central" 22:30 creada; las 3 tareas por instancia quedan activas en paralelo como respaldo de transicion (escriben en BD distintas, sin conflicto) — deshabilitarlas tras unos dias de sync central verificado. Pendiente B6-full: tabla sync_job con lock para workers paralelos, backoff exponencial por codigo HTTP.
- **Post-cutover pendiente**: instancias 8000/8001/8002 quedan congeladas (sin sync); atletas migran a central :8003 (deep-link ?athlete_id= ya funciona). Funnel publico :8443 sigue apuntando a la instancia de Ale — repuntar a central expone los 3 atletas sin auth, requiere decision del usuario o B3 primero.
- ~~**C1**: ciclo menstrual~~ **HECHO**: consentimiento por atleta en BD (`athlete.menstrual_tracking_consent` granted/revoked/null, auditable) — comanda `set-consent --athlete-id X --menstrual grant|revoke` (**Ale ya lo tiene otorgado, 2026-12-07** — ciclo visible en su dashboard y en central) (con las env vars de la instancia); revocar borra el snapshot almacenado. La captura requiere consentimiento `granted` en BD o `MENSTRUAL_TRACKING=true` en el `.env` (compatibilidad). El sync captura `/periodichealth-service/menstrualcycle/summary` a `cursor_json["menstrual_cycle"]`, athlete-state lo proyecta a hoy (`cycle`), el coach lo contextualiza y el dashboard muestra tarjeta. Fases: 1=menstrual, 2=folicular, 3=ovulatoria, 4=lútea. **Pendiente plataforma multiusuario: en onboarding preguntar a atletas con sex=F con dos alcances separados (procesar para su recuperación / compartir con entrenador) — el segundo requiere auth para distinguir al viewer.**
- **C2**: importar carreras desde la planilla Excel de participantes (inconsistencias conocidas: nombres Bellota/M José, Wale/Ingrid Rojel, fechas seriales Excel, una fecha inválida `6/12/0206`, distancias mezcladas).
- **C3**: `get_activity_workout` para adherencia a sesiones planificadas.
- **C4**: postular al Garmin Developer Program (acción manual del usuario; Personal API key es zona gris para multiusuario hospedado).

## Decisiones de diseño vigentes

- Umbrales: preferencia `device` > `derived` > `device_settings` para LTHR; los manuales siempre ganan. `device_settings` es la config vigente del reloj aplicada retrospectivamente, confianza 0.4, solo donde no hay evidencia del período.
- La API Personal de Garmin entrega exactamente lo mismo que el Settings.fit físico (validado byte a byte); no hace falta conectar relojes.
- Tailscale Funnel puede quedar activo en `:8443` para validaciones remotas temporales — apagar con `tailscale funnel --https=8443 off` (la app no tiene auth todavía).
