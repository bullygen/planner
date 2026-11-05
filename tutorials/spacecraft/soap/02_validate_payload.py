"""Edit PAYLOAD to validate another SOAP configuration."""

from __future__ import annotations

import json
from importlib.resources import files

from soap_adapter import SimulatorRequest

from soap_adapter import SoapAdapter
from soap_adapter import SoapSimulator


PAYLOAD = files('soap_adapter').joinpath('examples/spectrr_short.json')
adapter = SoapAdapter(SoapSimulator(auto_update=False))
result = adapter.run(SimulatorRequest(simulator="soap", operation="validate",
    payload=json.loads(PAYLOAD.read_text()), options={"native": True}))
print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
