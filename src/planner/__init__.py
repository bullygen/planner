"""APS для научных экспериментов; Python API поверх MSB и численных движков."""

__version__ = "0.1.1"

__all__ = ["World", "MissionPlanner", "__version__"]


def __getattr__(name):
    """Keep the stable facade import independent of optional scientific providers."""
    if name == "World":
        from planner.authoring import World
        globals()[name] = World
        return World
    if name == "MissionPlanner":
        from planner.runtime.runs.manipulator import MissionPlanner
        globals()[name] = MissionPlanner
        return MissionPlanner
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
