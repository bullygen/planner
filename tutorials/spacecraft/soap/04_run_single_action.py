"""Run one editable stop action."""

from __future__ import annotations

import json
from importlib.resources import files

from soap_adapter import SoapAction
from soap_adapter import SoapAdapter
from soap_adapter import SoapSimulator
from soap_adapter.adapter import propagation_request


PAYLOAD = files('soap_adapter').joinpath('examples/spectrr_short.json')
ACTION = SoapAction.stop(start_s=0.0, duration_s=3.0)
adapter = SoapAdapter(SoapSimulator(auto_update=False))
result = adapter.run(propagation_request(
    json.loads(PAYLOAD.read_text()), [ACTION], timeout_seconds=120.))
print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
