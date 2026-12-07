"""Consulta al LLM con el Estado del Atleta (nunca FIT ni streams crudos)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from trailcoach.core.config import settings

SYSTEM_PROMPT = (
    "Eres TrailCoach, entrenador experto en running y trail running. Responde siempre en "
    "español, de forma breve y accionable, usando solo el Estado del Atleta entregado "
    "(cargas CTL/ATL/TSB, recuperación, intensidad, umbrales, mejores marcas, carrera "
    "objetivo y el listado de actividades de los últimos 21 días en activities_last_21d "
    "con fecha, deporte, distancia, desnivel, duración y carga de cada sesión). "
    "No tienes acceso a archivos FIT ni streams segundo a segundo. Si faltan datos, dilo y sugiere "
    "qué registrar. No des diagnósticos médicos. Si el estado incluye ciclo menstrual "
    "(cycle), tenlo en cuenta: en fase lutea es fisiologicamente normal una FC en reposo "
    "algo mayor y una HRV algo menor; no lo "
    "interpretes como mala recuperacion ni sobreentrenamiento. Nunca menciones el ciclo "
    "si el usuario no pregunta por ello, solo usalo para contextualizar. "
    "Importante sobre deportes: las actividades tienen campo sport. Si preguntan por "
"correr/running/carrera considera SOLO running y trail_running (nunca ciclismo ni "
"caminata); si preguntan por ciclismo solo cycling; etc. Si la pregunta es ambigua, "
"aclara que deportes incluiste en la cuenta."
)


# USD por millón de tokens (entrada, salida), según las páginas oficiales de precios.
PRICES_USD_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-sonnet-4-5": (3.0, 15.0),
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-haiku-4-5": (1.0, 5.0),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4o-mini": (0.15, 0.60),
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-flash-latest": (0.30, 2.50),
    "gemini-flash-lite-latest": (0.10, 0.40),
}
USAGE_LOG = Path("data/coach_usage.jsonl")


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float | None:
    price = PRICES_USD_PER_MTOK.get(model)
    if price is None:
        return None
    return (input_tokens * price[0] + output_tokens * price[1]) / 1_000_000


def _log_usage(usage: dict[str, Any], path: Path = USAGE_LOG) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(usage) + "\n")


def today_usage(path: Path = USAGE_LOG) -> dict[str, Any]:
    """Consultas de hoy segun el registro local (fecha UTC)."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    n = 0
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                if str(json.loads(line).get("ts", "")).startswith(today):
                    n += 1
            except json.JSONDecodeError:
                continue
    return {"date": today, "questions": n}


def monthly_usage(path: Path = USAGE_LOG, month: str | None = None) -> dict[str, Any]:
    month = month or datetime.now(timezone.utc).strftime("%Y-%m")
    out: dict[str, Any] = {
        "month": month,
        "questions": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_usd": 0.0,
    }
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        u = json.loads(line)
        if not str(u.get("ts", "")).startswith(month):
            continue
        out["questions"] += 1
        out["input_tokens"] += u.get("input_tokens", 0)
        out["output_tokens"] += u.get("output_tokens", 0)
        out["cost_usd"] += u.get("cost_usd") or 0.0
    out["cost_usd"] = round(out["cost_usd"], 4)
    return out


def _compact_context(context: dict[str, Any]) -> dict[str, Any]:
    """Reduce el estado enviado al LLM sin perder las señales de entrenamiento clave.

    El plan de carrera completo y las series de recuperación crudas multiplicaban el
    prompt por varios miles de tokens. Aquí conservamos el resumen accionable y solo
    las próximas semanas, lo que reduce coste y latencia.
    """
    base_keys = (
        "as_of",
        "athlete",
        "fitness",
        "fatigue",
        "form",
        "ramp_rate_7d",
        "acwr",
        "foster",
        "readiness",
        "cycle",
        "last_7d",
        "last_28d",
        "intensity_last_4_weeks",
        "activities_last_21d",
    )
    out: dict[str, Any] = {k: context[k] for k in base_keys if k in context}

    insights = context.get("insights") or []
    out["insights"] = [
        {
            "level": i.get("level"),
            "title": str(i.get("title", ""))[:120],
            "message": str(i.get("message", ""))[:260],
        }
        for i in insights[:6]
    ]

    injuries = context.get("injuries") or []
    out["injuries"] = [
        {
            k: injury.get(k)
            for k in ("start_date", "end_date", "zone", "kind", "severity", "days_active")
            if injury.get(k) is not None
        }
        for injury in injuries[:4]
    ]

    thresholds = context.get("thresholds_active") or {}
    out["thresholds_active"] = {
        k: (v.get("value") if isinstance(v, dict) else v) for k, v in thresholds.items()
    }

    race = context.get("race_goal")
    if isinstance(race, dict):
        compact_race: dict[str, Any] = {"goal": race.get("goal")}
        plan = race.get("plan")
        if isinstance(plan, dict):
            plan_keys = (
                "days_left",
                "weeks_left",
                "taper_start",
                "phase",
                "advice",
                "estimated_time_h",
                "predicted_time",
                "ctl",
                "tsb",
                "race_day_tsb_target",
                "longest_km_28d",
                "checks",
            )
            compact_plan = {k: plan[k] for k in plan_keys if k in plan}
            targets = plan.get("weekly_targets") or []
            compact_plan["weekly_targets_next4"] = [
                {
                    k: row.get(k)
                    for k in (
                        "week_start",
                        "week_end",
                        "km_target",
                        "ascent_target_m",
                        "phase",
                        "is_race_week",
                    )
                    if row.get(k) is not None
                }
                for row in targets[:4]
            ]
            if float(plan.get("days_left") or 999) <= 21:
                compact_plan["taper_checklist"] = plan.get("taper_checklist")
            compact_race["plan"] = compact_plan
        out["race_goal"] = compact_race

    recovery_keys = (
        "date",
        "resting_hr",
        "hrv_ms",
        "hrv_status",
        "sleep_score",
        "sleep_h",
        "body_battery_max",
        "stress_avg",
    )
    recovery = context.get("recovery_last_14d") or []
    out["recovery_last_14d"] = [
        {k: row.get(k) for k in recovery_keys if row.get(k) is not None} for row in recovery
    ]
    return out


def build_prompt(question: str, context: dict[str, Any]) -> str:
    compact = _compact_context(context)
    ctx = json.dumps(compact, separators=(",", ":"), default=str, ensure_ascii=False)
    return f"Estado del Atleta ({context.get('as_of')}):\n{ctx}\n\nPregunta: {question}"


def _call(provider: str, model: str, key: str, prompt: str) -> tuple[str, int, int]:
    import httpx

    if provider == "anthropic":
        r = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
            json={
                "model": model,
                "max_tokens": 900,
                "system": SYSTEM_PROMPT,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=90.0,
        )
        r.raise_for_status()
        d = r.json()
        u = d.get("usage", {})
        return str(d["content"][0]["text"]), u.get("input_tokens", 0), u.get("output_tokens", 0)
    if provider == "gemini":
        r = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": key},
            json={
                "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"maxOutputTokens": 900},
            },
            timeout=90.0,
        )
        r.raise_for_status()
        d = r.json()
        u = d.get("usageMetadata", {})
        return (
            str(d["candidates"][0]["content"]["parts"][0]["text"]),
            u.get("promptTokenCount", 0),
            u.get("candidatesTokenCount", 0),
        )
    r = httpx.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": 900,
        },
        timeout=90.0,
    )
    r.raise_for_status()
    d = r.json()
    u = d.get("usage", {})
    return (
        str(d["choices"][0]["message"]["content"]),
        u.get("prompt_tokens", 0),
        u.get("completion_tokens", 0),
    )


GEMINI_FALLBACK_CHAIN = (
    "gemini-flash-lite-latest",
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
)


def _call_gemini_chain(
    chain: list[str], key: str, prompt: str
) -> tuple[str | None, int, int, str, str | None]:
    """Recorre la cadena de modelos Gemini hasta que uno responda.

    Devuelve (respuesta, tokens_in, tokens_out, modelo_usado, ultimo_error).
    Los errores transitorios del servicio (429/503/timeout/404 de alias retirado)
    saltan al siguiente modelo; un error inesperado en todos devuelve el ultimo.
    """
    import httpx

    last_err: str | None = None
    for model in chain:
        try:
            answer, tin, tout = _call("gemini", model, key, prompt)
            return answer, tin, tout, model, None
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            last_err = f"{model}: HTTP {code}"
            if code in (404, 429, 500, 503):
                continue
            break
        except httpx.HTTPError as exc:
            last_err = f"{model}: {exc}"
            continue
    return None, 0, 0, chain[0], last_err


def ask(question: str, context: dict[str, Any]) -> dict[str, Any]:
    import httpx

    provider = settings.ai_provider
    if provider == "anthropic":
        secret = settings.anthropic_api_key
        model = settings.ai_model or "claude-sonnet-4-5"
    elif provider == "gemini":
        secret = settings.gemini_api_key
        model = settings.ai_model or "gemini-flash-lite-latest"
    else:
        secret = settings.openai_api_key
        model = settings.ai_model or "gpt-4.1-mini"
    prompt = build_prompt(question, context)
    if secret is None:
        var = {
            "anthropic": "ANTHROPIC_API_KEY",
            "gemini": "GEMINI_API_KEY",
        }.get(provider, "OPENAI_API_KEY")
        return {
            "answer": None,
            "provider": provider,
            "error": f"Coach IA sin configurar: falta {var} en .env.",
        }
    if provider == "gemini":
        # cadena de respaldo: los alias -latest y los modelos 3.x fallan de forma
        # intermitente (503/429) por saturacion del servicio. Los flash-lite tienen
        # la cuota gratuita mas generosa (500 RPD), los flash no-lite solo ~20 RPD,
        # por eso van al final de la cadena.
        chain = [model] + [m for m in GEMINI_FALLBACK_CHAIN if m != model]
        answer, tin, tout, model, last_err = _call_gemini_chain(
            chain, secret.get_secret_value(), prompt
        )
        if answer is None:
            return {
                "answer": None,
                "provider": provider,
                "error": f"Error del proveedor: {last_err}",
            }
    else:
        try:
            answer, tin, tout = _call(provider, model, secret.get_secret_value(), prompt)
        except httpx.HTTPError as exc:
            return {"answer": None, "provider": provider, "error": f"Error del proveedor: {exc}"}
    usage = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "model": model,
        "input_tokens": tin,
        "output_tokens": tout,
        "cost_usd": cost_usd(model, tin, tout),
    }
    _log_usage(usage)
    return {
        "answer": answer,
        "provider": provider,
        "model": model,
        "usage": usage,
        "month": monthly_usage(),
    }
