"""Общий L1/L2: перенос immutable блока без solver, SOAP и научных вычислений.

Два искусственных действия показывают только контракты времени. Это не
сертификат физического исполнения. Для рабочего поиска: docs/L1_optimizer/README.md.
"""

import json

from mission_planner.domain import (Action, BlockContract, EngineProfile, Goals, ObservationGoal,
    ScenarioSnapshot, ScheduleCandidate)
from mission_planner.domain.block_decisions import prepare_block_starts
from mission_planner.domain.hierarchy import configuration_hash
from mission_planner.domain.plans import freeze_selection, insert_block, intent_from_schedule
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
from mission_planner.plugins.scheduler.checker import check_schedule


def example():
    scene=ScenarioSnapshot(frame="ICRF", name='structure-only',scenario='spacecraft',epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=30.,time_quantum_s=1.,config={},profile=EngineProfile(observation="eop", science="fisher", name='structure-only',twin='soap'))
    goals=Goals(name='goals'); actions=[]
    for index,start in enumerate((0.,3.)):
        key='action-'+str(index)
        goals.add(ObservationGoal(name=key,kind='point',target_id='synthetic',duration_s=2.))
        actions.append(Action(name=key,goal_id=key,kind='point',target_id='synthetic',start_s=start,duration_s=2.))
    source=check_schedule(ScheduleCandidate(name='source',scenario=scene,goals=goals,actions=actions))
    contract=BlockContract(name='structural-example',validated_config_hashes=[configuration_hash(scene)])
    block=freeze_selection(source,[a.name for a in actions],name='block',contract=contract)
    target=ScheduleCandidate(name='target',scenario=scene.clone(),goals=Goals(name='target-goals'))
    placed=insert_block(target,block,1.,{},name='placed',placement_id='B')
    intent=intent_from_schedule(placed,name='search')
    variables=[{'kind':'block_start','placement_id':'B','bounds':[5.,10.]}]
    proposal=DecisionCodec(intent,variables).decode([7.7])
    candidate=prepare_block_starts(proposal)
    assert candidate.blocks[0].start_s==8.
    assert [a.start_s for a in candidate.initial_schedule.actions]==[8.,11.]
    assert candidate.blocks[0].node.to_dict()==placed.blocks[0].node.to_dict()
    return {'variables':variables,'proposal_s':7.7,'actual_start_s':candidate.blocks[0].start_s,
            'action_starts_s':[a.start_s for a in candidate.initial_schedule.actions],
            'source_start_s':placed.blocks[0].start_s,'physical_execution':'not_run'}


if __name__=='__main__':
    print(json.dumps(example(),ensure_ascii=False,indent=2))
