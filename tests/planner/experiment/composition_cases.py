"""Синтетическое описание связей; не физический прогон совместного РСДБ."""
from planner.plugins.experiment.experiment_system import SYSTEM_FORMAT


def combined_system():
    return {'schema_version': SYSTEM_FORMAT, 'system_id': 'joint-observation',
        'epoch_utc': '2026-01-01T00:00:00Z', 'horizon_s': 300.,
        'components': [
            {'id':'sc-a','title':'Аппарат А','kind':'spacecraft','roles':['carrier','transmitter']},
            {'id':'sc-b','title':'Аппарат Б','kind':'spacecraft','roles':['carrier','transmitter']},
            {'id':'rx-a','title':'Прибор А','kind':'radio_receiver','roles':['instrument']},
            {'id':'rx-b','title':'Прибор Б','kind':'radio_receiver','roles':['instrument']},
            {'id':'ground','title':'Антенна наблюдения и приёма','kind':'antenna','roles':['carrier','receiver']},
            {'id':'ground-rx','title':'Наземный научный приёмник','kind':'radio_receiver','roles':['instrument']},
            {'id':'delivery','title':'Отдельная станция приёма','kind':'antenna','roles':['carrier','receiver']},
            {'id':'source','title':'Источник','kind':'radio_source','roles':['target']},
        ],
        'mounts': [{'instrument_id': instrument, 'carrier_id': carrier,
                    'position_m':[1.,0.,0.], 'quaternion_wxyz':[1.,0.,0.,0.]}
                   for instrument,carrier in [('rx-a','sc-a'),('rx-b','sc-b'),('ground-rx','ground')]],
        'connections': [
            {'id':'a-to-ground','transmitter_id':'sc-a','receiver_id':'ground'},
            {'id':'b-to-delivery','transmitter_id':'sc-b','receiver_id':'delivery'},
        ],
        'observations': [{'id':'vlbi','target_id':'source','instrument_ids':['rx-a','rx-b','ground-rx'],
                          'window_s':[20.,100.],'duration_s':40.}],
        'transfers': [{'id':'send-a','connection_id':'a-to-ground','observation_ids':['vlbi'],
                       'instrument_ids':['rx-a'],'window_s':[120.,180.],'deadline_s':200.},
                      {'id':'send-b','connection_id':'b-to-delivery','observation_ids':['vlbi'],
                       'instrument_ids':['rx-b'],'window_s':[120.,180.],'deadline_s':200.}]}

__test__ = False
