"""L2/L3 antennaarray: малые аналитические траектории, без миссии/нагрузки."""
from planner.plugins.twin.antenna.antennaarray import AntennaTwin

from tests.app.antenna.test_antenna_state import checked_plan


class Providers:
    def set_duration_provider(self, callback, *args): self.operation = callback
    def set_transition_provider(self, callback, *args): self.transition = callback


def test_gui_telemetry_exposes_count_and_help_defines_it(monkeypatch):
    from aps_app.adapters.web.telemetry import telemetry_summary, telemetry_series
    execution = AntennaTwin().simulate_nominal(checked_plan(monkeypatch, long_slew_threshold_deg=3.))
    summary = telemetry_summary(execution)
    field = next(f for f in summary['fields'] if f['field'] == 'long_slew_count')
    assert field['unit'] == '1'
    series = telemetry_series(execution, 'long_slew_count')
    assert series
    from planner.domain.configuration_help import configuration_help
    entries = configuration_help()['entries']
    help_entry = next(e for e in entries if e['path'] == ['config', 'stations', '*', 'long_slew_threshold_deg'])
    assert help_entry['unit'] == 'deg' and help_entry['scenarios'] == ['antennaarray']
