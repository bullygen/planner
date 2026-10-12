"""Run stop, leave one integration step free, then scan."""

from __future__ import annotations

import json
from pathlib import Path

from mission_planner.plugins.twin.soap_adapter import SoapAction, SoapAdapter, SoapSimulator
from mission_planner.plugins.twin.soap_adapter.adapter import propagation_request


PAYLOAD = "src/mission_planner/plugins/twin/soap_adapter/examples/spectrr_short.json"
ACTIONS = (
    SoapAction.stop(start_s=0.0, duration_s=1.0),
    SoapAction.scan(start_s=2.0, duration_s=2.0, velocity=(0.0, 0.0, 0.001)),
)
adapter = SoapAdapter(SoapSimulator(auto_update=False))
result = adapter.run(propagation_request(
    json.loads(Path(PAYLOAD).read_text()), ACTIONS, timeout_seconds=120.))
print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
