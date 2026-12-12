"""Контракт единиц на малых скалярах; без SOAP, native поиска и реальных каталогов."""
from types import SimpleNamespace as NS

from planner.domain.mission.objectives import objective_units


def test_pareto_axes_include_units(monkeypatch):
    from planner.runtime.plots import Figure, render_plot
    seen = []
    monkeypatch.setattr(Figure, "savefig", lambda self, *args, **kwargs:
                        seen.append((self.axes[0].get_xlabel(), self.axes[0].get_ylabel())))
    render_plot(NS(results={"front": [{"objectives": {"exposure": 2., "charge": 3.}}],
                            "objective_units": {"exposure": "h", "charge": "A h"}}), "pareto")
    assert seen == [("exposure, h", "charge, A h")]
