"""Total-power radiometer noise, in Jy/Hz/s, for independent polarizations.

SEFD is the declared system noise equivalent flux density at the operating point.
The Gaussian model holds its covariance fixed; it does not estimate self-noise,
gain drift, confusion, source structure or a calibration law from missing inputs.
NRAO: https://www.gb.nrao.edu/140foot/subpages/radio.html
https://www.gb.nrao.edu/~jmaddale/Education/ObservingTechniques.pdf
"""

import math

from mission_planner.errors import PlannerError


def radiometer_sigma(*, sefd_jy, bandwidth_hz, integration_s, polarizations, efficiency,
                     reference_integration_s=None):
    """RMS = SEFD/(eta sqrt(npol B t)); independent on/off adds inverse times.

    None reference means total power with a known subtracted baseline. An on/off
    observation must explicitly provide its actually usable reference exposure.
    The polarization convention assumes an unpolarized source, with 1 or 2
    independent, equally sensitive measurements of its flux density.
    """
    fields = {"sefd_jy": sefd_jy, "bandwidth_hz": bandwidth_hz, "integration_s": integration_s,
              "efficiency": efficiency}
    if reference_integration_s is not None:
        fields["reference_integration_s"] = reference_integration_s
    try:
        valid = all(type(value) in (int, float) and math.isfinite(value) and value > 0 for value in fields.values())
    except OverflowError:
        valid = False
    if not valid or type(polarizations) is not int or polarizations not in (1, 2) or efficiency > 1:
        raise PlannerError("RADIOMETER_INPUT_INVALID", "Нужны положительные SEFD/B/t, npol=1/2 и 0<eta<=1")
    inverse_root_time = 1 / math.sqrt(integration_s)
    if reference_integration_s is not None:
        inverse_root_time = math.hypot(inverse_root_time, 1 / math.sqrt(reference_integration_s))
    result = sefd_jy / efficiency / math.sqrt(polarizations) / math.sqrt(bandwidth_hz) * inverse_root_time
    if not math.isfinite(result) or result <= 0:
        raise PlannerError("RADIOMETER_NUMERIC_RANGE", "Шум вне представимого положительного численного диапазона")
    return result
