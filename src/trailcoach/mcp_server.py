"""Servidor MCP de TrailCoach: expone los datos del atleta como herramientas.

Permite consultar el entrenamiento desde clientes MCP (Devin CLI, Claude
Desktop, etc.) con lenguaje natural. Habla con la API local de TrailCoach;
requiere que el servidor web esté corriendo (`trailcoach serve`).

Uso: python -m trailcoach.mcp_server
"""

from __future__ import annotations

import json
import os

import httpx
from mcp.server.fastmcp import FastMCP

BASE_URL = os.environ.get("TRAILCOACH_API_URL", "http://127.0.0.1:8000")
TIMEOUT = 30.0

mcp = FastMCP("trailcoach")


def _get(path: str, **params: str | int | None) -> str:
    """GET a la API local y devuelve el JSON como texto compacto."""
    clean = {k: v for k, v in params.items() if v is not None}
    try:
        resp = httpx.get(f"{BASE_URL}{path}", params=clean, timeout=TIMEOUT)
        resp.raise_for_status()
    except httpx.ConnectError:
        return (
            f"Error: no se pudo conectar a TrailCoach en {BASE_URL}. "
            "Levanta el servidor con `trailcoach serve` y reintenta."
        )
    except httpx.HTTPStatusError as e:
        return f"Error {e.response.status_code} en {path}: {e.response.text[:500]}"
    return json.dumps(resp.json(), ensure_ascii=False, default=str)


@mcp.tool()
def get_athlete_state() -> str:
    """Estado actual del atleta: readiness, ACWR, PMC (fitness/fatiga/forma),
    cargas de 7 y 28 días, umbrales y avisos. Es el resumen maestro."""
    return _get("/v1/athlete-state")


@mcp.tool()
def get_recovery(days: int = 30) -> str:
    """Series de recuperación: sueño, HRV, Body Battery, estrés, respiración
    y FC en reposo. `days` es la ventana hacia atrás (máx. 365)."""
    return _get("/v1/recovery", days=min(max(days, 1), 365))


@mcp.tool()
def get_pmc(days: int = 90) -> str:
    """Curva PMC: CTL (fitness), ATL (fatiga) y TSB (forma) día a día."""
    return _get("/v1/pmc", days=min(max(days, 7), 730))


@mcp.tool()
def get_activities(limit: int = 20, from_date: str | None = None,
                  to_date: str | None = None) -> str:
    """Lista de actividades recientes (fecha, tipo, distancia, D+, duración,
    carga). Fechas en formato AAAA-MM-DD."""
    return _get("/v1/activities", limit=min(max(limit, 1), 100),
                from_date=from_date, to_date=to_date)


@mcp.tool()
def get_activity_detail(activity_id: str) -> str:
    """Detalle completo de una actividad: métricas, análisis de terreno
    (subidas/bajadas, VAM, carga excéntrica) y subidas repetidas."""
    return _get(f"/v1/activities/{activity_id}")


@mcp.tool()
def get_best_efforts(days: int = 730) -> str:
    """Mejores esfuerzos por duración (ritmo/potencia por km o tiempo)."""
    return _get("/v1/best-efforts", days=min(max(days, 30), 1825))


@mcp.tool()
def get_segment_repeats(days: int = 365) -> str:
    """Subidas repetidas detectadas: cuestas entrenadas varias veces con su
    progresión de tiempo/VAM/pulso."""
    return _get("/v1/segments/repeats", days=min(max(days, 30), 1095))


@mcp.tool()
def get_race_prediction() -> str:
    """Predicción de tiempo de carrera objetivo y plan semanal con
    checklist de taper."""
    return _get("/v1/race-goal")


@mcp.tool()
def get_thresholds() -> str:
    """Umbrales actuales del atleta (ritmo umbral, FC umbral) y su antigüedad."""
    return _get("/v1/athlete-thresholds")


@mcp.tool()
def get_weekly_load(weeks: int = 12) -> str:
    """Carga semanal histórica (load Garmin y TrailCoach)."""
    return _get("/v1/weekly-load", weeks=min(max(weeks, 1), 52))


@mcp.tool()
def get_weekly_intensity(weeks: int = 8) -> str:
    """Distribución de intensidad semanal (zonas aeróbica/anaeróbica)."""
    return _get("/v1/weekly-intensity", weeks=min(max(weeks, 1), 26))


@mcp.tool()
def get_load_comparison(weeks: int = 16) -> str:
    """Comparación de carga semanal: Garmin vs TrailCoach, por tendencia."""
    return _get("/v1/load-comparison", weeks=min(max(weeks, 4), 52))


@mcp.tool()
def get_training_effect(weeks: int = 16) -> str:
    """Efecto de entrenamiento semanal aeróbico/anaeróbico."""
    return _get("/v1/training-effect", weeks=min(max(weeks, 4), 52))


@mcp.tool()
def get_readiness_history(days: int = 30) -> str:
    """Evolución diaria del readiness (0-100) con sus componentes."""
    return _get("/v1/readiness/history", days=min(max(days, 7), 90))


@mcp.tool()
def get_sync_status() -> str:
    """Estado de la última sincronización con Garmin."""
    return _get("/v1/sync/status")


@mcp.tool()
def ask_coach(question: str) -> str:
    """Pregunta en lenguaje natural al Coach IA interno de TrailCoach,
    que responde usando el contexto completo del atleta."""
    resp = httpx.post(f"{BASE_URL}/v1/ask", json={"question": question},
                      timeout=120.0)
    resp.raise_for_status()
    return json.dumps(resp.json(), ensure_ascii=False, default=str)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
