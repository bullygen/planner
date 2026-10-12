"""Run one editable stop action."""

from __future__ import annotations

import json
from pathlib import Path

from mission_planner.plugins.twin.soap_adapter import SoapAction, SoapAdapter, SoapSimulator
from mission_planner.plugins.twin.soap_adapter.adapter import propagation_request


PAYLOAD = "src/mission_planner/plugins/twin/soap_adapter/examples/spectrr_short.json"
ACTION = SoapAction.stop(start_s=0.0, duration_s=3.0)
adapter = SoapAdapter(SoapSimulator(auto_update=False))
result = adapter.run(propagation_request(
    json.loads(Path(PAYLOAD).read_text()), [ACTION], timeout_seconds=120.))
print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
