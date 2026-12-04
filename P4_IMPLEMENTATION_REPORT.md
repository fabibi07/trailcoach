# P4 — Estado del atleta

Fecha: 2026-12-04  
Rama: `devin/p0-architecture`

## Alcance implementado

1. Ratio agudo/crónico (ACWR) con zonas de interpretación.
2. Monotonía y strain de Foster sobre los últimos 7 días (incluyendo días sin entrenar como 0).
3. Readiness diario 0-100 desde HRV vs línea base, sueño y forma (TSB), sin inventar datos faltantes.
4. Detección de posible enfermedad combinando FC en reposo alta + HRV bajo + respiración nocturna elevada.
5. Exposición en API y tarjetas del dashboard.

## Cambios principales

### Nuevo módulo `src/trailcoach/training/state.py` (funciones puras)

- `acwr(load_7d, load_28d)`: ratio de la semana actual sobre el promedio semanal de 28 días. Devuelve `None` si no hay base crónica — no inventa.
- `acwr_zone()`: `sweet_spot` (0,8-1,3), `high` (>1,3), `danger` (>1,5), `low` (<0,8).
- `foster(daily_loads)`: monotonía = media/desviación; strain = carga total × monotonía. Si la desviación es 0 (semana perfectamente uniforme o sin entrenar), la monotonía no es calculable y devuelve `None` en vez de un número artificial.
- `readiness(hrv, hrv_low, hrv_high, sleep_h, tsb)`: ponderación HRV 45 %, sueño 30 %, forma 25 %. Si falta un componente, su peso se reparte entre los presentes; si faltan todos, `score=None` y etiqueta "sin datos".

### API (`src/trailcoach/api/main.py`)

`/v1/athlete-state` ahora incluye:
- `acwr: {value, zone}`
- `foster: {monotony, strain}` (últimos 7 días, días sin entrenar cuentan como 0)
- `readiness: {score, label}`

Insight nuevo de strain alto (>5000): "Semana monótona y densa". El insight de ACWR ya existía en `insights.py` y se mantiene único (sin duplicar).

### Detección de enfermedad (`src/trailcoach/training/recovery.py`)

- Alerta `illness` (nivel alert) cuando coinciden FC en reposo ≥5 ppm sobre la mediana del mes **y** HRV bajo el rango habitual; si además la respiración nocturna está elevada, se menciona en el mensaje.
- Aviso `respiration` (nivel warn) cuando la respiración nocturna sube 2+ resp/min sobre la mediana del mes sin el resto del patrón.
- Ambas requieren al menos 7 días de historial; con pocos datos no se emite nada.

### Dashboard (`frontend/index.html`)

Panel "Estado del atleta" con tarjetas nuevas al inicio:
- **Readiness (0-100)** con etiqueta listo/moderado/bajo/descansar y color.
- **ACWR semana/mes** con etiqueta rango seguro/subiendo rápido/riesgo alto/descarga.
- **Monotonía 7d** con strain debajo.

Texto de ayuda del panel actualizado explicando las cuatro métricas.

## Validación con datos reales

`/v1/athlete-state` en servidor local reiniciado:

- `acwr`: 0,02 — zona `low` (semana casi sin carga; correcto: es una descarga).
- `foster`: monotonía 0,41, strain 2 (semana prácticamente sin entrenamiento).
- `readiness`: 50 — "bajo", coherente con el aviso de HRV bajo el rango.
- Insights presentes: `hrv warn`, `stale_threshold warn`, `form info`, `acwr info` (semana liviana), `ramp info`.

Los valores son consistentes con la realidad de las últimas semanas (poca actividad reciente), lo que valida que las métricas responden en ambas direcciones y no solo en semanas de carga alta.

## Validación técnica

- `ruff check src tests`: OK.
- `mypy src`: OK, 48 archivos.
- `pytest -q`: **147 passed** (7 tests nuevos: zonas ACWR, Foster uniforme/variado/indefinido, readiness alto/bajo/parcial/sin datos, enfermedad combinada, respiración aislada, caso normal).
- Sintaxis JS del dashboard verificada con `node --check`: OK.
- Servidor local `/health`: 200.

## Checklist de aceptación

- [x] ACWR con ventanas documentadas (7 vs 28 días).
- [x] Monotonía y strain de Foster con días de descanso incluidos.
- [x] Readiness con datos faltantes explícitos (nunca inventados).
- [x] Detección de enfermedad multiseñal con mínimo de historial.
- [x] Insights ordenados por urgencia y en español.
- [x] Tarjetas en dashboard con etiquetas e interpretación.
- [x] Tests sintéticos de escenarios de carga creciente, uniforme y recuperación.
- [x] `ruff`, `mypy`, `pytest` en verde.

## Limitaciones conocidas

1. ACWR acoplado (la semana actual también está dentro del crónico) puede subestimar picos; la variante desacoplada queda como mejora futura.
2. El strain de Foster usa carga primaria TSS; no incorpora carga excéntrica de bajadas (eso es de la fase de trail).
3. Readiness es una heurística transparente, no una métrica médica: los pesos están documentados en el código y pueden ajustarse con experiencia real.
4. La detección de enfermedad indica patrones compatibles, no diagnostica: el mensaje recomienda descansar y reevaluar.
5. No hay aún historial/gráfico de readiness en el tiempo (solo el valor actual); se puede agregar en una iteración de UI.
