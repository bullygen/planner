"""Antennaarray: выбор представлений и история реального исполнения сканов."""

from mission_planner.app.extensions import PlotView
from mission_planner.errors import PlannerError
from mission_planner.plugins.science.astrometry.antenna_science_view import SCIENCE_PLOTS
from mission_planner.plugins.science.astrometry.antenna_science_view import plot_subject
from mission_planner.plugins.science.astrometry.antenna_science_view import draw_information
from mission_planner.plugins.science.astrometry.antenna_science_view import draw_progress
from mission_planner.plugins.science.astrometry.antenna_science_view import draw_errors
from mission_planner.plugins.science.astrometry.antenna_science_view import draw_retention
from mission_planner.plugins.science.astrometry.antenna_quality_view import draw_quality


def draw_schedule(figure, axis, entity, kind, field):
    """Исполненная история, прерванные сканы и будущее расписание сети."""
    schedule = getattr(entity, 'schedule', entity)
    actions = getattr(schedule, "actions", [])
    history_names, interrupted_names, checkpoint = set(), set(), None
    if getattr(getattr(schedule, "scenario", None), "scenario", None) == "antennaarray":
        from mission_planner.plugins.twin.antenna.antenna_execution import completed_history_actions
        from mission_planner.plugins.twin.antenna.antenna_execution import execution_checkpoint
        from mission_planner.domain import Action
        checkpoint = execution_checkpoint(schedule.scenario)
        if checkpoint:
            history = completed_history_actions(schedule.scenario)
            history_names = {action.name for action in history}
            for index, record in enumerate(checkpoint["history"]["interrupted_scans"]):
                action = Action.from_dict(record["action"])
                action.set({"name": f"interrupted-{index}-{action.name}", "duration_s": record["elapsed_s"]})
                interrupted_names.add(action.name)
                history.append(action)
            actions = [*history, *actions]
    if not actions:
        raise PlannerError("PLOT_EMPTY", "Объект не содержит действий расписания")
    labels = sorted({r for action in actions for r in action.resources}) or ["План"]
    for index, action in enumerate(actions):
        for resource in action.resources or ["План"]:
            row = labels.index(resource)
            axis.barh(row, action.duration_s, left=action.start_s, height=.56,
                      color="#a63735" if action.name in interrupted_names else "#6a7785" if action.name in history_names else "#d59b38" if action.locked else "#157a87",
                      hatch="//" if action.name in interrupted_names else None, alpha=.8)
            if len(actions) < 30:
                axis.annotate(action.target_id, (action.start_s, row + .34), fontsize=7)
    axis.set(yticks=range(len(labels)), yticklabels=labels, xlabel="Время от эпохи, с", title="Расписание и занятость ресурсов")
    if checkpoint:
        from matplotlib.patches import Patch
        legend = []
        if history_names:
            legend.append(Patch(color="#6a7785", label="Выполненные сканы"))
        if interrupted_names:
            legend.append(Patch(facecolor="#a63735", hatch="//", label="Прерванные: качество не оценено"))
        axis.axvline(checkpoint["at_s"], color="#a63735", linestyle="--", label="Событие")
        axis.axvspan(checkpoint["at_s"], checkpoint["resume_s"], color="#d59b38", alpha=.2, label="Управляемое торможение")
        axis.legend(handles=[*legend, *axis.get_legend_handles_labels()[0]])


def provide_plot(entity, kind):
    """Вернуть только представления, которыми владеет антенный пакет."""
    if kind in {'antenna_sky', 'antenna_participation', 'antenna_coverage_time'}:
        draw = draw_quality
    elif kind in {'eop_information', 'eop_fisher'}:
        draw = lambda fig, ax, item, key, field: draw_information(fig, ax, item, key)
    elif kind in {'antenna_progress', 'antenna_scan_counts', 'antenna_sources', 'antenna_time'}:
        draw = lambda fig, ax, item, key, field: draw_progress(fig, ax, item, key)
    elif kind == 'eop_errors':
        draw = lambda fig, ax, item, key, field: draw_errors(fig, ax, item)
    elif kind == 'antenna_retention':
        draw = lambda fig, ax, item, key, field: draw_retention(fig, ax, item)
    elif (kind == 'schedule' and
          getattr(getattr(getattr(entity, 'schedule', entity), 'scenario', None), 'scenario', None) == 'antennaarray'):
        draw = draw_schedule
    else:
        return None
    return PlotView(draw=draw, subject=plot_subject, projection='aitoff' if kind == 'antenna_sky' else None)
