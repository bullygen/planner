"""Run a short propagation and retain its complete history."""

from __future__ import annotations

import json
from pathlib import Path

from mission_planner.ports.simulator import SimulatorRequest

from mission_planner.plugins.twin.soap_adapter import SoapAdapter, SoapSimulator


PAYLOAD = "src/mission_planner/plugins/twin/soap_adapter/examples/spectrr_short.json"
adapter = SoapAdapter(SoapSimulator(auto_update=False))
result = adapter.run(SimulatorRequest(simulator="soap", operation="propagate",
    payload=json.loads(Path(PAYLOAD).read_text()), options={"timeout_seconds": 120.}))
print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
