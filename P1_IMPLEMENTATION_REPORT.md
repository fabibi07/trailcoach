# P1 — Fiabilidad de umbrales y diagnóstico de cargas

Fecha: 2026-12-03  
Rama: `devin/p0-architecture`

## Alcance implementado

1. Detectar esfuerzos continuos de 20/30 minutos y excluir recuperaciones, pausas y ventanas de intervalos.
2. Detectar posibles tests por vueltas del reloj cercanas a 20 o 30 minutos.
3. Validar la intensidad del esfuerzo con FC, usando la segunda mitad de la ventana para evitar el sesgo del calentamiento.
4. Avisar cuando un umbral efectivo esté envejecido, con antigüedad configurable.
5. Diagnosticar actividades sin carga con causas accionables en CLI, API y dashboard.
6. Validar con datos reales sin sobrescribir umbrales manuales.

## Cambios principales

### Estimación de ritmo umbral

- Nueva ventana de esfuerzo continuo en `threshold_estimation.py`:
  - exige movimiento real;
  - exige fracción mínima de esfuerzo;
  - permite solo pausas cortas acotadas;
  - descarta recuperaciones largas de intervalos;
  - usa GAP como esfuerzo y velocidad como evidencia de movimiento.
- Evidencia guardada por candidato:
  - inicio y fin de ventana;
  - duración continua;
  - fracción de movimiento y de esfuerzo;
  - tipo de detección (`continuous_20min`, `continuous_30min`, `device_lap_20min`, `device_lap_30min`);
  - FC media total y FC media de la segunda mitad;
  - ratio FC/LTHR y confianza.
- La FC se promedia ponderada por tiempo, no por número de muestras.
- Un test fuerte validado por FC puede bastar como evidencia individual. Los esfuerzos débiles o incompletos siguen exigiendo tres actividades.
- El ritmo umbral de carrera se estima solo desde `running` de ruta/pista. `trail_running` queda excluido porque el terreno técnico puede hacer el GAP no comparable aunque el esfuerzo sea alto.
- Las vueltas del reloj de aproximadamente 20/30 minutos aumentan la confianza cuando coinciden con la ventana.

### Umbrales envejecidos

- Nuevo aviso para `ftp_pace_mps` y `lthr_bpm`.
- Antigüedad configurable por:
  - variable de entorno `STALE_THRESHOLD_WEEKS`;
  - opción CLI `estimate-thresholds --stale-weeks`.
- El aviso se calcula sobre el estado resultante de la estimación, no sobre umbrales automáticos antiguos que están siendo reemplazados.
- `/v1/athlete-state` expone el insight “Umbral desactualizado”.

### Actividades sin carga

- Nuevo diagnóstico por causa en `training/load.py`.
- `recalculate` devuelve `activities_without_load_details` con actividad, fecha, deporte y razones.
- CLI muestra causas en español.
- `/v1/activities/{id}/metrics` devuelve `missing_reasons`.
- El detalle de actividad del dashboard muestra la causa cuando no hay carga calculada.

## Validación con datos reales

Antes de aplicar se creó copia local de seguridad: `data/trailcoach.db.bak_p1`.

### Ritmo umbral

Antes existía un umbral automático problemático:

- `2026-10-01`: **2,8593 m/s ≈ 5:50/km**, método antiguo `gap_20min_x0.95_90d`.

Después de P1 ese valor desaparece por no estar respaldado como esfuerzo continuo validado. Los umbrales efectivos finales son:

| Desde | Valor | Ritmo aprox. | Método |
|---|---:|---:|---|
| 2025-11 | 3,3574 m/s | 4:58/km | `gap_20min_continuous_x0.95_90d` |
| 2026-03 | 2,9497 m/s | 5:39/km | `gap_20min_continuous_x0.95_90d` |
| 2026-04 | 3,0999 m/s | 5:23/km | `gap_20min_continuous_x0.95_90d` |
| 2026-11 | 3,3761 m/s | 4:56/km | `gap_20min_continuous_x0.95_90d` |

El valor rápido de noviembre no se conservó por coincidencia: ahora está respaldado por una ventana continua de alta intensidad. Por ejemplo, el 2026-11-07 hay aproximadamente 20 minutos continuos a 3,554 m/s con FC final de 167 ppm frente a LTHR de referencia 169 ppm.

### Carga de carrera

Carga mensual `rTSS` en running:

| Mes | Antes | Después | Interpretación |
|---|---:|---:|---|
| 2026-08 | 298,6 | 298,6 | Sin cambio |
| 2026-09 | 389,2 | 389,2 | Sin cambio |
| 2026-10 | 195,5 | **166,3** | Baja ~15 % al eliminar el umbral lento de octubre |
| 2026-11 | 355,4 | 355,4 | Se mantiene; el valor rápido queda validado por evidencia continua |

### Actividades sin carga

Siguen existiendo exactamente 2 actividades sin carga, pero ahora con causa explícita:

| Fecha | Actividad | Deporte | Causa |
|---|---|---|---|
| 2024-03-06 | `58e698e4…` | `training` | `missing_lthr_bpm` |
| 2024-04-11 | `6a88eafa…` | `training` | `missing_lthr_bpm` |

Ambas tienen pulso, pero en esas fechas no existe LTHR efectivo; por tanto HRSS/TRIMP no pueden calcularse sin inventar un umbral. La acción correcta es ingresar un LTHR manual histórico solo si el usuario lo conoce.

### Estado envejecido

Después de la estimación final:

- `ftp_pace_mps` ya no aparece envejecido porque existe evidencia reciente de noviembre.
- `lthr_bpm` sí aparece envejecido: 22,3 semanas desde 2026-07-01, fuente `device`.

También persisten avisos de discrepancia entre LTHR de dispositivo y LTHR derivado. No se reemplazó el valor del dispositivo automáticamente porque la prioridad vigente es manual > dispositivo/derivado según el tipo de umbral y porque el objetivo de P1 era avisar, no decidir un cambio fisiológico sin confirmación.

## Validación técnica

- `ruff check src tests`: OK.
- `mypy src`: OK, 46 archivos.
- `pytest -q`: **120 passed**.
- API local mediante TestClient:
  - `/`: 200
  - `/health`: 200
  - `/v1/athlete-state`: 200, incluye insight de LTHR envejecido
  - `/v1/activities/58e698e4-70e4-4a53-ac33-d14386dc81a0/metrics`: 200, `missing_reasons=["missing_lthr_bpm"]`
  - `/v1/activities/6a88eafa-a0ef-4b04-9947-f3efbc3e70d8/metrics`: 200, `missing_reasons=["missing_lthr_bpm"]`
- `sync-daily` real:
  - Garmin `auth=ok health=ok`
  - actividades nuevas: 0
  - bienestar importado: 4 días, 104 métricas
  - estimación y recálculo completaron con exit code 0

## Checklist de aceptación

- [x] Tests sintéticos para intervalos con recuperaciones.
- [x] Tests para esfuerzos continuos de 20 y 30 minutos.
- [x] Tests para vueltas de reloj de 20/30 minutos.
- [x] Tests de validación por FC y antigüedad configurable.
- [x] Tests de diagnóstico de actividades sin carga.
- [x] Umbral lento de 2026-10 eliminado por falta de evidencia válida.
- [x] No se sobrescribieron umbrales manuales.
- [x] Las 2 actividades sin carga muestran causa accionable.
- [x] CLI, API y dashboard exponen el diagnóstico.
- [x] `ruff`, `mypy` y `pytest` en verde.
- [x] `sync-daily` validado con datos reales.

## Limitaciones conocidas

1. Si no existe un esfuerzo continuo suficientemente intenso, TrailCoach no inventa un ritmo umbral; muestra evidencia insuficiente o aviso de antigüedad.
2. El LTHR del dispositivo sigue requiriendo renovación o confirmación manual. La discrepancia con el LTHR derivado queda como aviso para una fase posterior.
3. El diagnóstico explica por qué no hay carga, pero no repara actividades antiguas sin umbrales; eso requiere datos reales o un valor manual informado por el usuario.
4. La detección de vueltas depende de que los intervalos del dispositivo estén normalizados en la misma escala temporal que los streams.
