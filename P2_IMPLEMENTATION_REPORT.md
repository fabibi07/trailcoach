# P2 — Validación de calidad de datos y reimportación real

Fecha: 2026-12-04  
Rama: `devin/p0-architecture`

## Alcance implementado

1. Detectar problemas de calidad en streams normalizados: picos aislados de pulso, valores fisiológicamente imposibles, saltos de GPS/velocidad, posible cadence lock, pausas largas y pausas frecuentes.
2. Registrar evidencia trazable por actividad en `gap_summary`, sin modificar archivos RAW.
3. Corregir de forma mínima y conservadora solo valores imposibles en la copia normalizada.
4. Marcar cambios o ausencia de huso horario como información, sin degradar automáticamente la actividad.
5. Implementar reimportación real: una actividad editada en la fuente actualiza las filas normalizadas/derivadas y conserva la procedencia del RAW anterior y del RAW nuevo.
6. Exponer flags, resumen de gaps y revisiones de duplicados en API, CLI y dashboard.
7. Revalidar las actividades históricas existentes y recalcular cargas.

## Cambios principales

### Nuevo validador de streams

Nuevo módulo `src/trailcoach/ingest/quality.py` con `assess_stream_rows()`.

Detecta:

- **Pulso fuera de rango fisiológico** (`<30` o `>220 ppm`): se enmascara como ausente en normalized.
- **Picos aislados de pulso**: subida y bajada muy rápida que vuelve cerca de la línea base. Los cambios rápidos sostenidos no se marcan como artefacto porque pueden ser esfuerzo real.
- **Velocidades imposibles según deporte**:
  - `walking`/`hiking`: máximo 5 m/s.
  - `running`/`trail_running`: máximo 7 m/s.
  - otros deportes: guarda conservadora.
- **Violaciones de aceleración** como evidencia adicional de saltos GPS.
- **Posible cadence lock**: FC y cadencia numéricamente pegadas y covariando, incluyendo episodios parciales de al menos 5 minutos.
- **Pausas largas y frecuentes** usando un umbral adaptado al intervalo nominal de muestreo. Una actividad grabada cada 60 segundos no se confunde con una pausa.

Resultado por stream:

- filas normalizadas corregidas mínimamente;
- `quality_flags`;
- `data_quality` (`degraded` solo para anomalías severas);
- `gap_summary` con conteos, umbrales, correcciones y versión de validador.

`long_pause` y `frequent_pauses` son informativas: no degradan la actividad por sí solas.

### Ingesta y reimportación

`src/trailcoach/ingest/orchestrator.py` ahora:

- aplica validación de calidad durante la ingesta nueva;
- propaga flags a `SourceActivity` y a la actividad canónica;
- guarda el `gap_summary` real en `ActivityStreamSet`;
- implementa reimportación real cuando dedupe decide `REIMPORT`.

La reimportación:

- conserva el RAW antiguo inmutable;
- guarda el nuevo RAW como contenido independiente content-addressable;
- registra `previous_raw_sha256`, `raw_sha256`, fecha y razón (`content_changed` o `parser_changed`);
- reemplaza solo filas normalizadas/derivadas asociadas a la fuente reimportada;
- regenera streams, métricas, zonas y vueltas cuando corresponde;
- evita regenerar nada si el contenido y parser no cambiaron.

### Backfill histórico

`src/trailcoach/ingest/reprocess.py` incorpora `backfill_stream_quality()` y el CLI expone:

```powershell
python -m trailcoach.cli.main backfill-quality --athlete-id <uuid>
```

El backfill:

- nunca escribe RAW;
- cuando el provider puede reconstruir el stream desde RAW, evalúa esa reconstrucción para no perder evidencia de artefactos originales;
- reescribe solo el parquet normalized si faltan correcciones;
- actualiza `gap_summary`, flags y calidad;
- marca cambios de huso horario históricos comparando actividades consecutivas.

### API, CLI y dashboard

API:

- `GET /v1/dedupe/reviews?status=pending` lista revisiones de duplicados.
- `GET /v1/activities/{id}` incluye `data_quality`, `quality_flags` y `streams.gap_summary`.

CLI:

- `dedupe-reviews` lista duplicados pendientes o por estado.
- `backfill-quality` revalida streams históricos.

Dashboard:

- traducción de flags al español;
- panel “Calidad del dato” en el detalle de actividad;
- conteos de pulsos/velocidades corregidas y pausa máxima;
- panel “Duplicados por revisar”.

## Validación con datos reales

Antes de modificar datos históricos se creó copia local de seguridad:

- `data/trailcoach.db.bak_p2`

### Resultado del backfill

Actividades/streams históricos procesados: **318**.

Estado final:

| Medida | Resultado |
|---|---:|
| Streams con validador `p2.1` | 318/318 |
| Actividades `authoritative` | 304 |
| Actividades `degraded` | 14 |
| Velocidades imposibles corregidas en normalized | 787 muestras |
| Pulsos fuera de rango corregidos | 0 |
| Archivos RAW modificados | 0 |

Flags finales por actividad:

| Flag | Actividades | Interpretación |
|---|---:|---|
| `gps_jumps` | 14 | saltos de GPS/velocidad; degrada la actividad |
| `hr_spikes` | 0 | no se detectaron picos aislados suficientes |
| `possible_cadence_lock` | 0 | no se detectó cadence lock con la regla conservadora |
| `long_pause` | 92 | informativa; no degrada |
| `frequent_pauses` | 17 | informativa; no degrada |
| `timezone_changed` | 11 | cambio de huso/horario; informativa |

No quedan revisiones de duplicados pendientes.

### Impacto en cargas

Después del backfill se recalcularon cargas. Los umbrales efectivos de ritmo no cambiaron; el impacto principal fue eliminar velocidades GPS imposibles que inflaban rTSS.

Totales de carga:

| Métrica | Antes | Después | Cambio |
|---|---:|---:|---:|
| rTSS total | 12.856,95 | 12.227,15 | -629,80 (~-4,9 %) |
| carga primaria total | 17.210,67 | 17.060,69 | -149,98 (~-0,9 %) |
| HRSS total | 15.209,71 | 15.209,71 | sin cambio |

Ejemplos de actividades cuya carga estaba inflada por velocidad imposible:

| Actividad | rTSS antes | rTSS después |
|---|---:|---:|
| `b49193aa` running | 151,21 | 87,44 |
| `1e30db26` running | 168,17 | 86,25 |
| `a3d33e90` running | 51,02 | 46,73 |

La interpretación correcta no es que el entrenamiento fuera más fácil, sino que la velocidad GPS imposible había inflado el cálculo basado en ritmo. HRSS no cambió porque no depende de velocidad.

### Umbrales después de limpiar streams

La estimación posterior sigue produciendo los mismos umbrales efectivos de ritmo:

| Desde | Valor | Método |
|---|---:|---|
| 2025-11 | 3,3574 m/s | `derived/gap_20min_continuous_x0.95_90d` |
| 2026-03 | 2,9497 m/s | `derived/gap_20min_continuous_x0.95_90d` |
| 2026-04 | 3,0999 m/s | `derived/gap_20min_continuous_x0.95_90d` |
| 2026-11 | 3,3761 m/s | `derived/gap_20min_continuous_x0.95_90d` |

Esto indica que P2 no reabrió el problema de umbrales de P1: la limpieza afectó principalmente actividades con artefactos GPS puntuales.

## Validación técnica

- `ruff check src tests`: OK.
- `mypy src`: OK.
- `pytest -q`: **136 passed**.
- API local real reiniciada:
  - `/health`: 200
  - `/`: 200
  - `/v1/dedupe/reviews`: 200, `[]`
  - `/v1/activities/12edb43e41874d0a926f57f59e80e129`: 200
- Ejemplo real validado por API:
  - `data_quality=degraded`
  - `quality_flags=["gps_jumps"]`
  - `gap_summary.gps_speed.impossible_corrected=5`
- `sync-daily` real:
  - Garmin `auth=ok health=ok`
  - actividades nuevas: 0
  - bienestar: 4 días, 104 métricas
  - recálculo: 282 filas diarias, 1004 métricas de entrenamiento
  - exit code 0

Siguen existiendo las mismas 2 actividades antiguas sin carga por `missing_lthr_bpm`; no se inventó ningún LTHR histórico.

## Checklist de aceptación

- [x] Detectores sintéticos para pulso, GPS, pausas, cadence lock y huso horario.
- [x] Tests de ingesta nueva con `gap_summary` persistido.
- [x] Tests de reimportación real con RAW anterior y nuevo coexistiendo.
- [x] Tests de idempotencia cuando no cambia contenido ni parser.
- [x] Tests de backfill sin duplicar streams.
- [x] RAW no modificado.
- [x] Correcciones solo en normalized/features y trazadas en `gap_summary`.
- [x] Flags y calidad expuestos en API, CLI y dashboard.
- [x] Endpoint y panel de revisiones de duplicados.
- [x] Backfill aplicado a las 318 actividades reales.
- [x] Cargas recalculadas después de la corrección.
- [x] `ruff`, `mypy` y `pytest` en verde.
- [x] `sync-daily` validado contra Garmin real.

## Limitaciones conocidas

1. `possible_cadence_lock` es deliberadamente conservador. En los datos actuales no apareció, pero puede requerir ajuste futuro si hay episodios reales con FC y cadencia no exactamente iguales.
2. Las pausas largas pueden ser reales —por ejemplo, descanso, cruce o espera—; por eso son informativas y no degradan la actividad.
3. `timezone_changed` puede indicar viaje real o cambio de horario de verano. No se corrige automáticamente ninguna hora local.
4. La reimportación actualiza la actividad canónica cuando la fuente reimportada es primaria. Si una fuente secundaria cambia, queda trazada pero no reemplaza la primaria.
5. La deduplicación sigue dejando casos ambiguos como revisión manual; P2 solo los expone, no decide fusiones automáticas más agresivas.
6. Las correcciones de velocidad enmascaran valores imposibles como ausentes; no inventan velocidades interpoladas ni distancias alternativas.
