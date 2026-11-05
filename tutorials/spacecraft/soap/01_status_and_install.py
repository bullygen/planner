"""Print installed SOAP status without installation or network access."""

from __future__ import annotations

import json

from soap_adapter import SoapSimulator


simulator = SoapSimulator()
print(json.dumps(simulator.status(), ensure_ascii=False, indent=2))
