"""КРСДБ §25: экспорт сохранённого L1–L4 через общий код космического сегмента."""

from mission_planner.scenarios.spacecraft.spacecraft_report_common import space_segment_report

OBJECTIVES = ('uv_quality', 'image_quality_proxy', 'science_score', 'robustness_score')


def svlbi_plan_report(evaluation, *, ensemble=None, export_project_fingerprint=None):
    """Канонические цели КРСДБ сохраняются отдельно, отсутствующие остаются null."""
    return space_segment_report(evaluation, scenario_name='svlbi',
        schema_version='svlbi-plan-result-1.0', objective_names=OBJECTIVES,
        ensemble=ensemble, export_project_fingerprint=export_project_fingerprint)
