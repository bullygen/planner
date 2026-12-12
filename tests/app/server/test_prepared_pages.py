"""Page transport for generated rows; a partial collection cannot be adopted."""
import json

import pytest

from aps_app.projects.code.preparation.outputs import document
from planner.client.project_inputs import write_prepared_inputs
from planner.domain import DataProduct, MissionProject
from planner.errors import PlannerError


def packet():
    return {'format_id':'aps-prepared-configurations-1.1', 'entities':[{
        'type':'DataProduct', 'name':'world', 'format_id':'experiment-system-1.0', 'data':{'observations':[]}}],
        'collection_pages':[{'target':['entities','world','observations'], 'outputs':['a','b']}]}


def test_ordered_pages_from_public_writer_keep_rows_bases_and_original_project(tmp_path):
    rows = [{'id': f'scan-{i}', 'instrument_ids':['radio-a','radio-b'], 'duration_s':20., 'window_s':[i*50,i*50+40]}
            for i in range(2048)]
    project = MissionProject(name='paged-test')
    world = DataProduct(name='world', format_id='experiment-system-1.0', data={'observations':rows})
    project.add_item(world)
    pages = ['first','second','third','fourth']
    paths = {name:tmp_path/(name+'.json') for name in ['project','base',*pages]}
    bases = {'custom':[{'key':'original','value':20}]}
    write_prepared_inputs(project, {'outputs':paths}, {'world':'world'}, collections=bases, page_outputs={
        ('entities','world','observations'):pages, ('collections','custom'):['base']})
    header = paths['project'].read_bytes()
    assert json.loads(header)['entities'][0]['data']['observations'] == []
    assert world.data['observations']==rows and bases['custom'][0]['key']=='original'
    read = document(header, read_page=lambda name:paths[name].read_bytes())
    assert read['entities'][0]['data']['observations']==rows
    assert read['collections']==bases


def test_pages_require_explicit_version_resolver_and_distinct_outputs():
    value = packet()
    with pytest.raises(PlannerError, match='PREPARATION_COLLECTION_INVALID'):
        document(json.dumps(value).encode())
    value['format_id']='aps-prepared-configurations-1.0'
    with pytest.raises(PlannerError, match='PREPARATION_INVALID'):
        document(json.dumps(value).encode(), read_page=lambda _:b'[]')
    value=packet()
    value['collection_pages'][0]['outputs']=['a','a']
    with pytest.raises(PlannerError, match='PREPARATION_COLLECTION_INVALID'):
        document(json.dumps(value).encode(), read_page=lambda _:b'[]')


def test_duplicate_row_between_pages_and_conflicting_inline_values_are_rejected():
    value=packet()
    with pytest.raises(PlannerError, match='COLLECTION_ID_INVALID'):
        document(json.dumps(value).encode(), read_page=lambda _:b'[{"id":"same"}]')
    value['entities'][0]['data']['observations']=[{'id':'inline'}]
    with pytest.raises(PlannerError, match='PREPARATION_COLLECTION_INVALID'):
        document(json.dumps(value).encode(), read_page=lambda _:b'[]')


def test_page_node_budget_and_total_snapshot_bytes_are_enforced():
    value=packet()
    many=json.dumps([{'id':str(i)} for i in range(5001)]).encode()
    with pytest.raises(PlannerError, match='SCRIPT_OUTPUT_LIMIT'):
        document(json.dumps(value).encode(), read_page=lambda _:many)
    value['collection_pages'][0]['outputs']=list('abcde')
    def large_page(name):
        return json.dumps([{'id':name,'text':' ' * 900_000}]).encode()
    with pytest.raises(PlannerError, match='PREPARATION_LIMIT'):
        document(json.dumps(value).encode(),read_page=large_page)
