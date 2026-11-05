"""Antennaarray L3: резерв по интервалам, без планирования и симуляции.

Три заданные станции и временный перерыв наблюдений: нулевой резерв
переходит в нехватку, затем восстанавливается. Геометрия здесь не оценивается.
"""

import json

from mission_planner.domain import EngineProfile, ScenarioSnapshot
from mission_planner.physics.antenna.antenna_network import network_availability


def example():
    """Вернуть сохраняемый отчёт по минимальному структурному snapshot."""
    scenario=ScenarioSnapshot(frame="ICRF", name='count-only',scenario='antennaarray',epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=20.,time_quantum_s=1.,profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name='count-only'),config={'minimum_stations_per_science_scan':3,
            'stations':[{'station_id':'A','observation_unavailable':[[5.,10.]]},
                        {'station_id':'B'},{'station_id':'C'}]})
    report=network_availability(scenario)
    assert report['structural_redundancy']==-1
    assert report['insufficient_stations_duration_s']==5.
    assert [r['structural_redundancy'] for r in report['intervals']]==[0,-1,0]
    return report


if __name__=='__main__':
    print(json.dumps(example(),ensure_ascii=False,indent=2))
