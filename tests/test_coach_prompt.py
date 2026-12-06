"""Compactación del contexto enviado al Coach IA."""

import json

from trailcoach.ai.coach import _compact_context, build_prompt


def _context(days_left: int = 90) -> dict:
    return {
        "as_of": "2026-12-06",
        "athlete": {"display_name": "Test"},
        "fitness": {"ctl": 30},
        "fatigue": {"atl": 20},
        "form": {"tsb": 10},
        "insights": [
            {"level": "info", "title": f"Insight {i}", "message": "x" * 400} for i in range(8)
        ],
        "injuries": [],
        "thresholds_active": {"lthr_bpm": {"value": 170, "source": "device"}},
        "race_goal": {
            "goal": {"name": "Carrera", "race_date": "2027-03-06"},
            "plan": {
                "days_left": days_left,
                "weeks_left": 12,
                "phase": "build",
                "weekly_targets": [
                    {
                        "week_start": f"2026-12-{7 + i:02d}",
                        "week_end": f"2026-12-{13 + i:02d}",
                        "km_target": 20 + i,
                        "ascent_target_m": 800,
                        "phase": "build",
                        "is_race_week": False,
                    }
                    for i in range(8)
                ],
                "taper_checklist": [{"date": "2027-03-01", "label": "preparar"}],
                "checks": [],
            },
        },
        "intensity_last_4_weeks": [],
        "recovery_last_14d": [
            {
                "date": "2026-12-06",
                "resting_hr": 50,
                "hrv_ms": 60,
                "hrv_status": "BALANCED",
                "sleep_score": 80,
                "sleep_h": 7.5,
                "body_battery_max": 90,
                "body_battery_min": 20,
                "stress_avg": 30,
                "respiration_sleep_brpm": 14,
                "respiration_day_brpm": 15,
            }
        ],
    }


def test_compact_context_recorta_plan_y_recuperacion():
    compact = _compact_context(_context())

    plan = compact["race_goal"]["plan"]
    assert len(plan["weekly_targets_next4"]) == 4
    assert "weekly_targets" not in plan
    assert "taper_checklist" not in plan
    assert len(compact["insights"]) == 6
    assert compact["thresholds_active"] == {"lthr_bpm": 170}

    recovery = compact["recovery_last_14d"][0]
    assert recovery["hrv_ms"] == 60
    assert "respiration_day_brpm" not in recovery
    assert "body_battery_min" not in recovery


def test_compact_context_incluye_taper_solo_cerca_de_carrera():
    compact = _compact_context(_context(days_left=10))
    assert compact["race_goal"]["plan"]["taper_checklist"] == [
        {"date": "2027-03-01", "label": "preparar"}
    ]


def test_build_prompt_es_compacto():
    context = _context()
    prompt = build_prompt("¿cómo voy?", context)
    full = json.dumps(context, indent=1, default=str, ensure_ascii=False)

    assert len(prompt) < len(full) * 0.75
    assert "weekly_targets_next4" in prompt
    assert '\n "athlete"' not in prompt
