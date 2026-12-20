"""Explicit historical input provider for regression tests."""


def demo(domain="antennaarray", *, seed=42, **options):
    from tests.fixtures import antenna, spacecraft, interferometry
    module = {"antennaarray": antenna, "spacecraft": spacecraft, "svlbi": interferometry}[domain]
    return module.demo_intent(seed=seed, **options)
