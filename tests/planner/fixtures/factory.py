"""Explicit historical input provider for regression tests."""


def demo(scenario="antennaarray", *, seed=42, **options):
    from tests.planner.fixtures import antenna, spacecraft, interferometry, training
    module = {"antennaarray": antenna, "spacecraft": spacecraft, "svlbi": interferometry, "training": training}[scenario]
    return module.demo_intent(seed=seed, **options)

__test__ = False
