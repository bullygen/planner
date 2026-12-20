from __future__ import annotations

import re
import math
import unittest
from copy import deepcopy
from importlib.resources import files

from soap_adapter import SoapAction
from soap_adapter.issues import (
    load_catalog,
    parse_soap_issues,
    status_from_issues,
    strip_ansi,
)
from soap_adapter.payload import (
    load_payload,
    validate_payload,
    with_actions,
)
from soap_adapter.contracts import SimulationStatus
import pytest

EXAMPLE = files("soap_adapter").joinpath("examples/spectrr_short.json")


def test_native_payload_uses_unit_quaternions_without_changing_orientation_or_input(tmp_path):
    from scipy.spatial.transform import Rotation
    from soap_adapter.payload import prepare_payload
    payload, source = load_payload(EXAMPLE)
    initial = payload['spacecraft']['quaternion']
    target = (Rotation.from_quat(initial, scalar_first=True) *
              Rotation.from_rotvec([1e-4, 2e-4, 3e-4])).as_quat(scalar_first=True)
    payload = with_actions(payload, [SoapAction.slew(0, 1, target * (1 + 2e-7))])
    original = deepcopy(payload)
    prepared, _ = prepare_payload(payload, source_dir=source, run_dir=tmp_path, files_dir=tmp_path / 'Files')
    for before, after in ((initial, prepared['spacecraft']['quaternion']),
            (payload['attitude_modes']['slew_motion']['parameters'][0]['quaternion'],
             prepared['attitude_modes']['slew_motion']['parameters'][0]['quaternion'])):
        assert math.isclose(math.hypot(*after), 1., rel_tol=0., abs_tol=2e-16)
        rotation = Rotation.from_quat(before, scalar_first=True).inv() * Rotation.from_quat(after, scalar_first=True)
        assert rotation.magnitude() < 1e-15
    assert payload == original
    assert {k: v for k, v in prepared['spacecraft'].items() if k != 'quaternion'} == {
        k: v for k, v in original['spacecraft'].items() if k != 'quaternion'}
    assert not validate_payload(prepared)


@pytest.mark.parametrize('quaternion', [[2., 0., 0., 0.], [0., 0., 0., 0.], [1., 0., 0.]])
def test_preparation_does_not_turn_invalid_quaternion_into_valid_input(tmp_path, quaternion):
    from soap_adapter.payload import prepare_payload
    payload, source = load_payload(EXAMPLE)
    payload['spacecraft']['quaternion'] = quaternion
    prepared, _ = prepare_payload(payload, source_dir=source, run_dir=tmp_path, files_dir=tmp_path / 'Files')
    assert prepared['spacecraft']['quaternion'] == quaternion
    assert any(issue.code == '1241_quaternion' for issue in validate_payload(prepared))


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
        self.assertIn("0642_LOCAL_NUMBER", codes)
        self.assertIn("0633_LOCAL_ACTION_BOUNDS", codes)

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
            self.assertIn("2233_SOAP_EXHAUST_VELOCITY" if key == "effective_exhaust_velocity_body_m_s" else "2266_SOAP_THRUSTER_PARAMETERS", {i.code for i in validate_payload(broken)})
        for key in engine:
            broken = deepcopy(self.payload)
            del broken["control_systems"]["pulse_engines"]["parameters"][0][key]
            self.assertIn("2266_SOAP_THRUSTER_PARAMETERS", {i.code for i in validate_payload(broken)})

    def test_wheel_inertia_must_describe_supported_physical_rotor(self) -> None:
        self.assertEqual(validate_payload(self.payload), ())
        for moments in ([.001, .001, .02388], [.013, .014, .02388], [0., 0., .01]):
            broken = deepcopy(self.payload)
            broken["control_systems"]["reaction_wheels"]["parameters"][0]["inertia"] = moments
            self.assertIn("2270_SOAP_WHEEL_SYMMETRY" if moments[0] != moments[1] else "1630_WHEEL_INERTIA_INVALID", {i.code for i in validate_payload(broken)})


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
