# P5 — Motor de trail: análisis de terreno por actividad

Fecha: 2026-12-04  
Rama: `devin/p0-architecture`

## Alcance implementado (núcleo)

1. Separación de tiempo y distancia en subida (>5 %), bajada (<-5 %) y llano, por actividad.
2. VAM: mejor ritmo de ascenso sostenido al menos 5 minutos (m verticales/hora).
3. Carga excéntrica de bajada como estimación heurística etiquetada (metros de bajada por hora).
4. Exposición en API y detalle de actividad del dashboard.

## Cambios

### `src/trailcoach/training/trail.py` (nuevo, funciones puras)

- `climb_split(t, alt, dist)`: pendiente calculada con ventana de ~30 m horizontales para no amplificar ruido de GPS/barómetro; suma tiempo/distancia/desnivel por categoría.
- `best_vam(t, alt, window_s=300)`: mejor VAM sostenido; `None` si la actividad es más corta que la ventana — no inventa.
- `eccentric_load_estimate(descent_m, duration_s)`: índice simple m/h de bajada, explícitamente etiquetado como estimación para comparar sesiones del mismo atleta.

### API (`src/trailcoach/api/views.py`)

- `GET /v1/activities/{id}/metrics` ahora incluye `trail` para `running`, `trail_running` y `hiking` cuando hay stream con altitud y distancia: tiempos/distancias por terreno, desnivel en subida/bajada, `best_vam_mh`, `eccentric_load_est` y `eccentric_is_estimate=true`.

### Dashboard (`frontend/index.html`)

- Sección "Análisis de terreno" en el detalle de actividad: tarjetas de minutos/km subiendo y bajando, mejor VAM y carga excéntrica, con texto de interpretación en español que aclara qué es estimado.

## Validación

### Con datos reales

Actividad de trail real (`040c3d55…`):
- 4036 s (67 min) subiendo · 3,8 km; 2121 s (35 min) bajando · 4,0 km; llano 641 s.
- D+ en tramos de subida: 758,8 m; D- en bajadas: 746,8 m.
- Mejor VAM 5 min: **840 m/h**.
- Carga excéntrica estimada: **409 m/h**.

### Técnica

- `ruff`: OK · `mypy`: OK · `pytest`: **150 passed** (3 tests nuevos de perfiles sintéticos: subida/bajada separadas, VAM, excéntrica).
- Servidor `/health` 200 tras reinicio.

## Limitaciones conocidas

1. El GAP ya existía en los streams; esta fase agrega el análisis por terreno, no recalcula carga por pendiente. Integrar esfuerzo por pendiente en la carga (rTSS/HRSS de trail) queda como siguiente iteración de trail.
2. La carga excéntrica es un índice heurístico, no una medida fisiológica: está etiquetada en la UI como estimada.
3. La pendiente depende de la calidad del barómetro/GPS; la ventana de 30 m reduce pero no elimina el ruido.
4. La comparación de rendimiento en segmentos repetidos queda pendiente para una iteración posterior de esta fase.

## Checklist

- [x] Subidas y bajadas separadas, nunca mezcladas en una sola métrica.
- [x] VAM con ventana mínima documentada y `None` cuando no aplica.
- [x] Estimaciones etiquetadas como estimadas.
- [x] Tests con perfiles sintéticos de pendiente.
- [x] Validación con actividad real de trail.
- [x] `ruff`, `mypy`, `pytest` en verde.
