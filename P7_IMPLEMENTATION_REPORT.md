# P7 — Carrera objetivo: predicción por D+ y checklist de taper

## Alcance implementado

### Predicción de tiempo con rango (estimada, desde datos propios)
- `km_effort()`: equivalencia 100 m D+ ≈ 1 km llano (etiquetada como estimada).
- `effort_ratio()`: km-esfuerzo/hora de cada actividad larga (≥1 h, ≥5 km).
- `predict_time_h()`: escenarios optimista/central/conservador usando la mediana
  y percentiles 25/75 de los ratios reales del atleta en los últimos 90 días.
- Requiere ≥3 muestras; si no hay, la UI lo explica en vez de inventar un número.
- La etiqueta `estimated` y el método viajan en la API y se muestran en la UI.

### Checklist de taper con fechas
- `taper_checklist()`: 7 hitos desde el inicio del taper hasta la víspera
  (recorte de volumen, material, hidratos, sueño, descanso).

### Plan semanal orientativo
- `weekly_targets()`: progresión de km y D+ semana a semana con rampa ≤10 %,
  tope en los objetivos de la carrera y recorte de 30-50 % en taper.

## Validación con datos reales

- Carrera a 92 días: predicción 3,8 h (optimista) / 3,9 h (central) / 4,4 h
  (conservadora) con 21 actividades de referencia.
- Plan de 14 semanas: parte en 21,6 km/975 m actuales y termina en taper de
  7,6 km la semana de carrera.

## Verificación

- `ruff`: OK · `mypy`: OK (50 archivos) · `pytest`: **163 passed** (6 nuevos).
- Tests: km-esfuerzo, rechazo de sesiones cortas, orden del rango de predicción,
  mínimo de muestras, fechas del checklist, rampa ≤10 % y recorte de taper.
