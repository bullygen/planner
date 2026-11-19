"""Условия общего опыта читают состояния реального антенного L3, не константы формы."""


def condition(component, goals, *, phase="precondition", value=0.0, operator=">=", unit="deg"):
    return {
        "name": "antenna-height",
        "component_id": component,
        "goal_ids": goals,
        "phase": phase,
        "state_source": "antenna_station",
        "expression": {
            "kind": "threshold",
            "field": "el_deg",
            "operator": operator,
            "value": value,
            "unit": unit,
        },
    }

__test__ = False
