"""Write explicit synthetic receiver-mode inputs for the common scenario CLI.

python tutorials/scenarios/07_svlbi_receiver_modes.py --output data/scenarios/svlbi/receiver-modes
mission-planner scenario svlbi --intent data/scenarios/svlbi/receiver-modes/intent.json     --operation optimize --attributes data/scenarios/svlbi/receiver-modes/search.json

The search requires SOAP through SoapAdapter. Science is off. These numbers
illustrate the API and do not constitute an approved receiver configuration.
"""

# Начальное состояние и механика радиотелескопа взяты из общей учебной модели SOAP.
from planner.presets.spacecraft import build_spacecraft_input, resource_inputs, soap_configuration

from planner.presets.interferometry import interferometer_session

from planner.plugins.scheduler.spacecraft.calibrated_scans import observation_sequence

import argparse
import json
from pathlib import Path


def build_interferometry_input(*, seed=42, scan_count=6, service_s=2.0):
    """Три наземные станции и бортовой GP3. Чувствительность, небо и точность калибровки учебные."""
    # Калибратор и учебный источник находятся в одном направлении.
    return interferometer_session(
        band="GP3",
        sample_rate_hz=4e9,
        calibrator_offset_deg=0.,
        scan_duration_s=10.,
        service_s=service_s,
        scan_count=scan_count,
        seed=seed,
    )


def inputs():
    source = build_interferometry_input(scan_count=3)
    modes = {}
    for name, band, rate, route, power in (
        ("low", "GP3", 4000000000.0, [0.0, 0.5, 0.5, 0.0, 0.0, 0.0, 0.0], 12.0),
        ("high", "GP4", 8000000000.0, [0.0, 0.0, 0.0, 0.5, 0.5, 0.0, 0.0], 30.0),
    ):
        modes[name] = {
            "label": f"{band}: synthetic recording mode",
            "bands": [band],
            "recording_streams": [
                {
                    "band": band,
                    "representation": "real",
                    "sample_rate_hz": rate,
                    "bits_per_sample": 2,
                    "streams": 2,
                    "group_fractions": route,
                }
            ],
            "additional_power_w": power,
            "service_power_w": 20.0,
            "service_duration_s": 2.0,
            "provenance": {
                "kind": "synthetic",
                "flight_validated": False,
                "purpose": "receiver-mode API example",
            },
        }
    source.scenario.config["receiver_modes"] = modes
    for station in source.scenario.config["stations"]:
        station["bands"] = ["GP3", "GP4"]
        station["sefd_jy"]["GP4"] = 2500.0
    anchor = next((g.name for g in source.goals.get_items() if g.kind == "science_scan"))
    search = {
        "variables": [
            {
                "kind": "svlbi_receiver_mode",
                "goal_id": anchor,
                "choices": list(modes),
                "type": "int",
                "bounds": [0, 1],
            }
        ],
        "population": 4,
        "generations": 1,
        "mode": "pareto",
        "compute_budget": {
            "cpu_count": 1,
            "rss_bytes": 512 * 1024**2,
            "wall_time_s": 40.0,
            "cpu_time_s": 40.0,
            "simulator_calls": 60,
        },
    }
    return (source, search)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/scenarios/svlbi/receiver-modes"))
    args = parser.parse_args()
    source, search = inputs()
    args.output.mkdir(parents=True, exist_ok=True)
    for name, value in (("intent.json", source.to_dict()), ("search.json", search)):
        (args.output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    print(args.output)


if __name__ == "__main__":
    main()
