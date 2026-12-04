# P6 — Segmentos de subida repetidos (Trail II)

## Alcance implementado

- Nuevo módulo `src/trailcoach/training/segments.py`:
  - `extract_climbs()`: extrae subidas sostenidas (pendiente ≥ 5 %, largo ≥ 150 m,
    desnivel ≥ 20 m) tolerando baches de ≤ 20 s sin cortar el segmento.
    Por cada subida: distancia, D+, pendiente media, tiempo, VAM y pulso medio.
  - `find_repeats_in_activity()`: detecta repeticiones de la misma cuesta dentro
    de una sesión (entrenamiento de repetición o vueltas al mismo circuito).
  - `match_across_activities()`: empareja subidas entre actividades por firma de
    perfil (distancia ±8 %, desnivel ±8 %, pendiente ±1,5 puntos).

## Limitación honesta y etiquetado

Los streams normalizados no guardan lat/lon, por lo que la coincidencia entre
actividades es **heurística por perfil, sin GPS** y va etiquetada como
`estimated` en la API y como "estimado" en la UI. La probabilidad de que dos
cerros distintos coincidan en los tres parámetros dentro de esas tolerancias
es baja, pero no nula. Dentro de una misma actividad la confianza es alta.

## Exposición

- `GET /v1/activities/{id}/metrics` → `trail.climbs` y `trail.climb_repeats`.
- `GET /v1/segments/repeats?days=365` → subidas repetidas entre actividades,
  con mejor marca, última vez y progresión.
- Dashboard: tabla "Subidas de la sesión" en el detalle de actividad, aviso de
  fatiga entre repeticiones, y panel "Tus subidas repetidas" en Resumen.

## Validación con datos reales

- 86 subidas repetidas detectadas en el último año.
- Ejemplos: cuesta de 34,8 m D+ repetida 12 veces (mejor 172 s); cuesta de
  22,4 m D+ ×11 (mejor 86 s, VAM 938); cuesta de 31,6 m D+ ×10.
- Detalle de actividad incluye subidas con VAM y pulso medio por subida.

## Verificación

- `ruff`: OK · `mypy`: OK (50 archivos) · `pytest`: **157 passed** (7 nuevos).
- Tests: subida única, lomas ignoradas, bache que no corta, repeticiones
  intra-sesión, emparejamiento entre actividades, rechazo de perfiles distintos,
  pulso medio.
