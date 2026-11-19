"""ВИРК-М/БРТК: только готовые отсчёты, без орбиты, SOAP или L4."""

import pytest
from planner.plugins.twin.spacecraft.spacecraft_link_views import project_rows


def geometry(action='send-a', index=0, **changes):
    return {'action_id': action, 'link_index': index, 'ground_elevation_deg': 0.,
            'mount_solutions_deg': [[0., 15.], [180., 165.]], 'direction_mount': [1., 0., 0.],
            'mechanically_visible': True, 'radio_visible': False,
            'max_direction_rate_deg_s': .25, 'minimum_mean_direction_rate_deg_s': .3,
            'direction_rate_status': 'exceeded', 'dynamic_status': 'unknown_dynamic_margin', **changes}


def test_projection_is_one_record_at_a_time_without_deepcopy():
    class Opaque:
        def __deepcopy__(self,memo):pytest.fail('Несвязанные payload не копируются')
    touched=[]
    def rows():
        for index in range(2):
            touched.append(index)
            yield {'time_s':index,'opaque':Opaque(),'downlink_geometry':[geometry()]}
    result=project_rows(rows(),None)
    assert touched==[]
    assert next(result)['time_s']==0 and touched==[0]
    assert next(result)['virk_ground_elevation_deg']==0 and touched==[0]
    assert next(result)['virk_elevation_deg']==15 and touched==[0]
    assert next(result)['virk_elevation_deg']==165 and touched==[0]
    assert next(result)['time_s']==1 and touched==[0,1]
