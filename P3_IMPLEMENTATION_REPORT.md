# P3 — Tarjetas pendientes del dashboard

Fecha: 2026-12-04  
Rama: `devin/p0-architecture`

## Alcance implementado

1. Estrés diario visible como tarjeta con interpretación.
2. Respiración nocturna (y diurna promedio) en la pestaña Recuperación.
3. Comparación de carga Garmin (EPOC nativo) vs carga TrailCoach (TSS) por semana, sin mezclar unidades.
4. Tendencia semanal del efecto de entrenamiento aeróbico/anaeróbico reportado por el reloj.

## Cambios principales

### API (`src/trailcoach/api/views.py`)

- `GET /v1/load-comparison?weeks=N`: suma semanal de `training_load_native` (Garmin) y de la carga primaria calculada por TrailCoach, solo de la fuente primaria de cada actividad y sin actividades reemplazadas. Respuesta: `week`, `garmin_load`, `trailcoach_load`, `activities`.
- `GET /v1/training-effect?weeks=N`: promedio y máximo semanal de `aerobic_training_effect`, promedio de `anaerobic_training_effect` y número de sesiones. Las métricas de fuentes no primarias se ignoran para no duplicar.

### Recuperación (`src/trailcoach/training/recovery.py`)

- `wellness_series` ahora incluye `respiration_sleep_brpm` (respiración media durante el sueño) y `respiration_day_brpm` (promedio diurno) desde `WellnessSourceMetric`, respetando la prioridad de fuente vigente.

### Dashboard (`frontend/index.html`)

Pestaña Resumen:
- Panel **Carga Garmin vs TrailCoach**: dos líneas con ejes independientes y texto que aclara explícitamente que no son la misma escala ni se pueden sumar; lo útil es que las tendencias se muevan juntas.
- Panel **Efecto de entrenamiento semanal**: barras de efecto aeróbico/anaeróbico promedio, línea de máximo aeróbico, línea de referencia en TE 3 y textos de interpretación en español.

Pestaña Recuperación:
- Tarjetas nuevas: **Estrés diario** (con etiqueta bajo/moderado/alto) y **Respiración nocturna**.
- Panel **Respiración nocturna**: serie nocturna y diurna con texto sobre línea base individual y señal de enfermedad/fatiga.

Cada panel indica fuente implícita (reloj Garmin vía métricas nativas) y las series ya traen fecha por punto.

## Validación

### Técnica

- `ruff check src tests`: OK.
- `mypy src`: OK, 47 archivos.
- `pytest -q`: **140 passed** (4 tests nuevos de contrato API: agregación semanal, exclusión de fuente no primaria y respiración en recuperación).
- Sintaxis del JS del dashboard verificada con `node --check`: OK.
- IDs de gráficos y llamadas de renderizado verificados en el HTML.
- Corrección en `tests/conftest.py`: el engine en memoria usa `StaticPool` y `check_same_thread=False` para que el `TestClient` pueda usar la misma base desde su hilo.
- El `TestClient` se importa de forma perezosa dentro del fixture para no romper el guardián de arquitectura (`test_no_network_or_garminconnect_dependency`), que exige que el core no cargue librerías de red.

### Con datos reales (servidor local reiniciado)

- `/health`: 200 — `{"status":"ok"}`
- `/v1/load-comparison?weeks=8`: 200, ej. `2026-W42 garmin_load=609.3 trailcoach_load=460.6 (3 actividades)`
- `/v1/training-effect?weeks=8`: 200, ej. `2026-W42 aerobic_avg=2.87 aerobic_max=5.0 anaerobic_avg=1.6 (3 sesiones)`
- `/v1/recovery?days=7`: 200, incluye `respiration_sleep_brpm` (ej. 14.0 resp/min) y `respiration_day_brpm`
- `/`: 200

## Estados vacíos

- Sin actividades en la ventana: los endpoints devuelven `[]` y los gráficos quedan vacíos sin error.
- Sin dato de estrés o respiración un día: la serie muestra hueco (`connectNulls` solo une tramos) y la tarjeta muestra `-`.

## Limitaciones conocidas

1. La carga nativa de Garmin (EPOC) y el TSS de TrailCoach miden cosas parecidas con escalas distintas: el panel nunca las suma ni calcula un ratio; solo compara tendencias.
2. El efecto de entrenamiento es el valor que reporta el reloj; TrailCoach no lo recalcula ni lo valida fisiológicamente.
3. La respiración diurna depende de que Garmin la registre ese día; puede haber huecos.
4. No se agregó alerta automática de respiración elevada; eso corresponde a la fase de estado del atleta (readiness/enfermedad).

## Checklist de aceptación

- [x] Estrés diario visible con interpretación.
- [x] Respiración nocturna visible con su serie.
- [x] Carga Garmin vs TrailCoach sin mezclar unidades.
- [x] Tendencia semanal del efecto de entrenamiento.
- [x] Cada tarjeta/panel con texto de interpretación en español.
- [x] Estados vacíos sin errores.
- [x] Tests de contrato API nuevos.
- [x] `ruff`, `mypy`, `pytest` en verde.
- [x] Servidor local validado con datos reales.
