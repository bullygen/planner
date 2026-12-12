"""Explicit historical input provider for regression tests."""
from functools import partial


def demo(scenario="antennaarray", *, seed=42, **options):
    from tests.fixtures import antenna, spacecraft, interferometry, training_inputs as training
    module = {"antennaarray": antenna, "spacecraft": spacecraft, "svlbi": interferometry, "training": training}[scenario]
    return module.demo_intent(seed=seed, **options)


def plugin():
    from planner.runtime.extensions import ApplicationPlugin, ExampleTemplate
    return ApplicationPlugin(name="regression-inputs", examples={
        name: ExampleTemplate(title=name, factory=partial(demo, name), instruction="Regression input")
        for name in ("antennaarray", "spacecraft", "svlbi", "training")})
