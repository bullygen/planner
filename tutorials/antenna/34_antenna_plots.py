"""Antennaarray L4/UI: графики шести заданных уравнений, без симулятора/MC.

Эти данные проверяют форму API, не точность ПВЗ какой-либо реальной сети.
"""

from types import SimpleNamespace
import numpy as np

from mission_planner.domain import Action, EngineProfile, EnsembleResult, ScenarioSnapshot, SyntheticDataset
from mission_planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
from mission_planner.plugins.science.antenna.antenna_progress import observation_progress
from mission_planner.plugins.science.antenna.antenna_statistics import summarize_eop_errors


def example():
    """Создать готовые для render_plot объекты из явно заданной линейной задачи."""
    scales=np.array([1e-9,1e-9,1e-5])
    scenario=ScenarioSnapshot(frame="ICRF", name='linear-example',scenario='antennaarray',epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=30.,time_quantum_s=1.,profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name='linear-example'),
        config={'science':{'prior_covariance_scaled':(np.eye(3)*100.).tolist()}})
    actions=[Action(name=f'scan-{i}',goal_id=f'g-{i}',kind='science_scan',target_id=f'source-{i}',
                    start_s=5.+10*i,duration_s=5.,resources=['A','B','C']) for i in range(2)]
    records=[{'scan_id':a.name,'scan_end_s':a.get_end_s()} for a in actions for _ in range(3)]
    progress=observation_progress(SimpleNamespace(schedule=SimpleNamespace(scenario=scenario,actions=actions),executed_actions=actions),records)
    data=SyntheticDataset(name='linear-data',scenario=scenario,schedule_hash='analytic-example',records=records,
        arrays={'design':np.vstack((np.eye(3),np.eye(3))).tolist(),'covariance':(np.eye(6)*.8+.2).tolist(),
                'residual':[0.]*6,'truth_scaled':[0.]*3,'parameter_names':['xp_rad','yp_rad','ut1_s'],
                'parameter_scales':scales.tolist(),'observation_progress':progress})
    science=FisherScienceEngine().infer(data)
    samples=[]
    for weight,error in [(0.25,[1.,2.,3.]),(0.75,[-1.,1.,0.])]:
        samples.append({'weight':weight,'science':{'metrics':{'identifiable':True},'inference':{
            'parameter_names':['xp_rad','yp_rad','ut1_s'],'truth':[0.]*3,'estimate':(np.asarray(error)*scales).tolist(),
            'covariance':np.diag(scales**2).tolist()}}})
    ensemble=EnsembleResult(name='saved-errors',schedule_hash='analytic-example',samples=samples,
                            summary={'inference':summarize_eop_errors(samples,.95)})
    return science,ensemble


if __name__=='__main__':
    science,ensemble=example()
    print('Линейная задача: кривые времени, Фишера и готовых ошибок созданы; симуляция не запускалась.')
    print('Точки:',len(science.inference['information_accumulation']['curve']))
