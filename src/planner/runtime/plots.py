"""Ленивые Matplotlib figures для Python, CLI и browser inspectors без pyplot globals."""

import threading
from io import BytesIO

from planner.errors import PlannerError
from planner.runtime.engines.dependencies import require_module
from planner.runtime.telemetry import telemetry_series

FigureCanvasAgg = require_module('matplotlib.backends.backend_agg', extra='models').FigureCanvasAgg
Figure = require_module('matplotlib.figure', extra='models').Figure
_DRAW_LOCK = threading.Lock()


def render_plot(entity, kind, *, field=None, plugins=None, planner=None):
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
        if kind == 'schedule' and planner is not None:
            entity = planner.materialize(entity)
        if view is not None:
            view.draw(figure, axis, entity, kind, field)
        elif kind == "schedule":
            from planner.runtime.telemetry.schedule_plot import draw_schedule_rows
            draw_schedule_rows(figure, axis, entity, planner=planner)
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
