"""Ленивые Matplotlib figures для Python, CLI и browser inspectors без pyplot globals."""

import threading
from io import BytesIO

from planner.errors import PlannerError
from planner.runtime.dependencies import require_module
from planner.runtime.telemetry import telemetry_series

FigureCanvasAgg = require_module('matplotlib.backends.backend_agg', extra='models').FigureCanvasAgg
Figure = require_module('matplotlib.figure', extra='models').Figure
_DRAW_LOCK = threading.Lock()


def render_plot(entity, kind, *, field=None, plugins=None):
    """Вернуть PNG по фактическим результатам; отсутствие данных не рисует фиктивную кривую."""
    # Font renderer Matplotlib разделяет caches даже между независимыми Figure.
    with _DRAW_LOCK:
        figure = Figure(figsize=(11, 5.2), dpi=110, layout="constrained", facecolor="#f8fafc")
        FigureCanvasAgg(figure)
        from planner.runtime.extensions import plot_view
        view = plot_view(entity, kind, plugins)
        projection = view.projection if view is not None else None
        spherical = projection is not None
        axis = figure.add_subplot(111, projection=projection) if spherical else figure.subplots()
        if not spherical:
            axis.spines[["top", "right"]].set_visible(False)
        axis.grid(alpha=.16)
        axis.set_axisbelow(True)
        schedule = getattr(entity, "schedule", entity)
        if view is not None:
            view.draw(figure, axis, entity, kind, field)
        elif kind == "schedule":
            actions = getattr(schedule, "actions", [])
            if not actions:
                raise PlannerError("PLOT_EMPTY", "Объект не содержит действий расписания")
            labels = sorted({r for action in actions for r in action.resources}) or ["План"]
            for action in actions:
                for resource in action.resources or ["План"]:
                    row = labels.index(resource)
                    axis.barh(row, action.duration_s, left=action.start_s, height=.56,
                              color="#d59b38" if action.locked else "#157a87", alpha=.8)
                    if len(actions) < 30:
                        axis.annotate(action.target_id, (action.start_s, row + .34), fontsize=7)
            axis.set(yticks=range(len(labels)), yticklabels=labels, xlabel="Время от эпохи, с", title="Расписание и занятость ресурсов")
        elif kind == "resources":
            description, groups = telemetry_series(entity, field, plugins=plugins)
            for group in groups:
                # Точки не утверждают непрерывность состояния между отсчётами,
                # различными сканами или разрывами native telemetry.
                axis.plot([p[0] for p in group["points"]], [p[1] for p in group["points"]],
                          ".", markersize=4, label=group["label"])
            if description["zero_limit"]:
                axis.axhline(0, color="#a63735", linewidth=1, linestyle="--", label="Предел запаса")
            axis.legend()
            axis.set(xlabel="Время от эпохи, с", ylabel=description["unit"] or "Единицы не указаны",
                     title=description["label"])
        elif kind == "pareto":
            front = getattr(entity, "results", {}).get("front", [])
            if not front or len(front[0]["objectives"]) < 2:
                raise PlannerError("PLOT_EMPTY", "Нужен Парето-фронт с двумя или более целями")
            keys = list(front[0]["objectives"])
            axis.scatter([row["objectives"][keys[0]] for row in front], [row["objectives"][keys[1]] for row in front], c="#157a87")
            units = entity.results.get("objective_units", {})
            labels = [f"{key}, {units.get(key, 'единица не указана')}" for key in keys[:2]]
            axis.set(xlabel=labels[0], ylabel=labels[1], title="Допустимые решения Парето")
        else:
            raise PlannerError("PLOT_KIND_INVALID", "Неизвестный вид графика")
        stream = BytesIO()
        figure.savefig(stream, format="png", metadata={"Software": "Matplotlib"})
        return stream.getvalue()
