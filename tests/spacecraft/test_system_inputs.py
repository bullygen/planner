"""Описание SOAP-входа не создаёт несуществующий наземный исполнитель."""
from mission_planner.app.registry import EngineRegistry
from mission_planner.app.system_inputs import describe_system_input
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent


def test_spacecraft_descriptor_exposes_one_body_and_catalogue_without_native_run():
    source=demo_intent(exposure_s=3,scan_count=1)
    source.scenario.config['stations']=[{'station_id':'ground-description-only'}]
    before=source.to_dict()
    result=describe_system_input(EngineRegistry().application_plugins(),source)
    stateful=[row for row in result['objects'] if row['stateful']]
    assert [row['id'] for row in stateful]==['spacecraft']
    assert stateful[0]['roles']==['carrier']
    assert all(row['id']!='ground-description-only' for row in result['objects'])
    assert result['clock']['epoch_utc']==source.scenario.epoch_utc
    assert source.to_dict()==before
