"""Install/update the stable SOAP release and print connector status."""

from __future__ import annotations

import json

from mission_planner.plugins.twin.soap_adapter import SoapSimulator


simulator = SoapSimulator()
print(json.dumps(simulator.status(), ensure_ascii=False, indent=2))
