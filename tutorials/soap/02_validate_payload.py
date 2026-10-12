"""Edit PAYLOAD to validate another SOAP configuration."""

from __future__ import annotations

import json
from pathlib import Path

from mission_planner.ports.simulator import SimulatorRequest

from mission_planner.plugins.twin.soap_adapter import SoapAdapter, SoapSimulator


PAYLOAD = "src/mission_planner/plugins/twin/soap_adapter/examples/spectrr_short.json"
adapter = SoapAdapter(SoapSimulator(auto_update=False))
result = adapter.run(SimulatorRequest(simulator="soap", operation="validate",
    payload=json.loads(Path(PAYLOAD).read_text()), options={"native": True}))
print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
