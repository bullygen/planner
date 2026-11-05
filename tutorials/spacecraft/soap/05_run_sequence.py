"""Run stop, leave one integration step free, then scan."""

from __future__ import annotations

import json
from importlib.resources import files

from soap_adapter import SoapAction
from soap_adapter import SoapAdapter
from soap_adapter import SoapSimulator
from soap_adapter.adapter import propagation_request


PAYLOAD = files('soap_adapter').joinpath('examples/spectrr_short.json')
ACTIONS = (
    SoapAction.stop(start_s=0.0, duration_s=1.0),
    SoapAction.scan(start_s=2.0, duration_s=2.0, velocity=(0.0, 0.0, 0.001)),
)
adapter = SoapAdapter(SoapSimulator(auto_update=False))
result = adapter.run(propagation_request(
    json.loads(PAYLOAD.read_text()), ACTIONS, timeout_seconds=120.))
print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
