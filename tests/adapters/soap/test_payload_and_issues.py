from __future__ import annotations

import re
import unittest
from copy import deepcopy
from importlib.resources import files

from mission_planner.plugins.twin.soap_adapter import SoapAction
from mission_planner.plugins.twin.soap_adapter.issues import (
    load_catalog,
    parse_soap_issues,
    status_from_issues,
    strip_ansi,
)
from mission_planner.plugins.twin.soap_adapter.payload import (
    load_payload,
    validate_payload,
    with_actions,
)
from mission_planner.ports.simulator import SimulationStatus

EXAMPLE = files("mission_planner.plugins.twin.soap_adapter").joinpath("examples/spectrr_short.json")


class PayloadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.payload, _ = load_payload(EXAMPLE)

    def test_example_and_safe_sequence(self) -> None:
        self.assertEqual(validate_payload(self.payload), ())
        result = with_actions(
            self.payload,
            (
                SoapAction.stop(0, 1),
                SoapAction.scan(2, 2, (0, 0, 0.001)),
            ),
        )
        self.assertEqual(validate_payload(result), ())
        self.assertEqual(result["simulation"]["interval"], 5.0)

    def test_stop_scan_touching_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "24"):
            with_actions(
                self.payload,
                (SoapAction.stop(0, 1), SoapAction.scan(1, 2, (0, 0, 0.1))),
            )

    def test_counts_quaternion_and_time_are_validated(self) -> None:
        broken = deepcopy(self.payload)
        broken["geometry"]["polygons"]["count"] = 4
        broken["spacecraft"]["quaternion"] = [1, 1, 0, 0]
        broken["simulation"]["start_time"] = "not-a-time"
        codes = {issue.code for issue in validate_payload(broken)}
        self.assertIn("1321_polygons.parameters", codes)
        self.assertIn("1241_quaternion", codes)
        self.assertIn("1141_start_time", codes)

    def test_non_finite_number_and_action_bounds_are_rejected(self) -> None:
        broken = deepcopy(self.payload)
        broken["spacecraft"]["mass"] = float("nan")
        broken["attitude_modes"] = {
            "stop_motion": {
                "count": 1,
                "parameters": [
                    {
                        "start_time": "2014-08-23T08:29:47.000",
                        "stop_time": "2014-08-23T08:29:50.000",
                    }
                ],
            }
        }
        codes = {issue.code for issue in validate_payload(broken)}
        self.assertIn("LOCAL_NUMBER", codes)
        self.assertIn("LOCAL_ACTION_BOUNDS", codes)

    def test_action_factories_validate_parameters(self) -> None:
        self.assertEqual(SoapAction.dump(1, 2).kind, "dump")
        with self.assertRaises(ValueError):
            SoapAction.slew(0, 1, (1, 1, 0, 0))
        with self.assertRaises(ValueError):
            SoapAction.scan(0, 1, (1, 2))

    def test_propulsion_requires_explicit_units_fuel_and_thrust(self) -> None:
        engine = {"position": [1., 0., 0.], "effective_exhaust_velocity_body_m_s": [0., 2000., 0.],
                  "propellant_mass_kg": 2., "max_thrust_n": 1.}
        self.payload["control_systems"]["pulse_engines"] = {"count": 1, "parameters": [engine]}
        self.assertEqual(validate_payload(self.payload), ())
        for key, value in [("effective_exhaust_velocity_body_m_s", [0., 0., 0.]),
                           ("propellant_mass_kg", -1.), ("max_thrust_n", 0.), ("mass", 2.)]:
            broken = deepcopy(self.payload)
            broken["control_systems"]["pulse_engines"]["parameters"][0][key] = value
            self.assertIn("1451_pulse_engines.parameters", {i.code for i in validate_payload(broken)})
        for key in engine:
            broken = deepcopy(self.payload)
            del broken["control_systems"]["pulse_engines"]["parameters"][0][key]
            self.assertIn("1451_pulse_engines.parameters", {i.code for i in validate_payload(broken)})

    def test_wheel_inertia_must_describe_supported_physical_rotor(self) -> None:
        self.assertEqual(validate_payload(self.payload), ())
        for moments in ([.001, .001, .02388], [.013, .014, .02388], [0., 0., .01]):
            broken = deepcopy(self.payload)
            broken["control_systems"]["reaction_wheels"]["parameters"][0]["inertia"] = moments
            self.assertIn("1461_reaction_wheels.parameters", {i.code for i in validate_payload(broken)})


class IssueCatalogueTests(unittest.TestCase):
    @staticmethod
    def _concrete(template: str) -> str:
        return re.sub(r"<[^>]+>", "X", template)

    def test_every_catalogue_row_is_executable(self) -> None:
        for entry in load_catalog():
            if entry.code in {"—", "-"} and entry.message_template == "вывод отсутствует":
                continue
            text = self._concrete(entry.message_template)
            issues = parse_soap_issues(text, "")
            with self.subTest(entry=entry):
                self.assertTrue(issues)
                expected = entry.code if entry.code not in {"—", "-"} else None
                if expected is not None:
                    concrete_code = expected.replace("[i]", "[X]").replace("[block]", "[X]")
                    self.assertIn(concrete_code, {issue.code for issue in issues})
                    matching = next(issue for issue in issues if issue.code == concrete_code)
                    self.assertEqual(matching.description, entry.description)
                self.assertIn(entry.severity, {issue.severity for issue in issues})

    def test_ansi_unknown_and_required_edge_codes(self) -> None:
        text = (
            "\x1b[31m#21 NO PLAN FOR COMBINING 3 REACTION WHEELS\x1b[0m\n"
            "\x1b[31#24 Scan modes self overlap\n"
            "#31 Too much rotation: phi = 7\n"
            "#FUTURE_77 something new"
        )
        issues = parse_soap_issues(text, "")
        self.assertEqual(strip_ansi("\x1b[31mred\x1b[0m"), "red")
        self.assertTrue({"21", "24", "31", "FUTURE_77"}.issubset({i.code for i in issues}))
        self.assertEqual(status_from_issues(issues), SimulationStatus.INFEASIBLE)

    def test_exit_zero_input_error_and_unnumbered_warning(self) -> None:
        issues = parse_soap_issues(
            "No model of magnetic field for this year (< 2015 or > 2025)",
            "#1110_interval Interval not given",
            exit_code=0,
        )
        self.assertEqual(status_from_issues(issues), SimulationStatus.INPUT_INVALID)
        self.assertIn("warning", {issue.severity for issue in issues})


if __name__ == "__main__":
    unittest.main()
