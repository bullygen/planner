"""Pages of already published correlations for one schedule and immutable dataset."""
from collections import Counter

from aps_app.projects.calendar.series import channels, saved_rows
from planner.errors import PlannerError
from planner.physics.astrometry import ARRAY_VISIBILITY_FORMAT


def baseline_page(project, publications, job, output, plan, step, store, *, dataset, a, b, offset, limit):
    candidates = (entity for _, _, entity, _, field in channels(project,publications,job,output,plan,step)
                  if field=='records' and entity.name==dataset and entity.provenance.get('format_id')==ARRAY_VISIBILITY_FORMAT)
    data = next(candidates,None)
    if data is None:
        raise PlannerError('RUN_FIELD_MISSING','Набор совместных видностей отсутствует у выбранного расписания')
    stations = data.scenario.config['science']['participants']
    if (a is None)!=(b is None) or a is not None and (a not in stations or b not in stations or a>=b):
        raise PlannerError('PAGE_INVALID','Выберите записанный порядок участников базы')
    counts = Counter()
    rows = []
    for row in saved_rows(store,project.name,data,'records'):
        pair = (row['station_a'],row['station_b'])
        counts[pair] += 1
        if pair==(a,b) and offset < counts[pair] <= offset+limit:
            rows.append(row)
    blocked = Counter()
    reasons = Counter()
    rejected = []
    rejected_count = 0
    for row in data.provenance.get('rejected',[]):
        pair = tuple(row.get('baseline',()))
        if len(pair)==2:
            blocked[pair]+=1
        if pair==(a,b) or not pair:
            reasons[row['reason']]+=1
            rejected_count += 1
            if offset < rejected_count <= offset+limit:
                rejected.append(row)
    delay = data.provenance.get('delay_model') or {}
    def origin(key):
        station = stations[key]
        ref = station.get('input_ref',key)
        execution = data.provenance['model_results'][ref]
        native = delay.get('native_calls',{}).get(key,{})
        return {'id':key,'instrument':station['instrument'],'band':station['band'],
                'clock_std_s':station['clock_std_s'],'execution':execution['name'],
                'orbit_sha256':native.get('inputs',{}).get('orbit',{}).get('sha256')}
    return {'dataset':dataset,'pairs':[{'a':x,'b':y,'count':counts[x,y],'rejected':blocked[x,y]}
                                         for x,y in sorted(counts.keys()|blocked.keys())],
            'records':rows,'reasons':dict(reasons),'next_offset':offset+limit if counts[a,b]>offset+limit else None,
            'rejections':rejected, 'rejection_count':rejected_count,
            'next_rejection_offset':offset+limit if rejected_count>offset+limit else None,
            'participants':[origin(a),origin(b)] if a else [],'clock':delay.get('clock_anchor'),
            'convention':delay.get('baseline_convention'),'model':delay.get('model'),'upstream_commit':delay.get('upstream_commit'),
            'receiver':data.scenario.config['science']['receiver_id'],'as_of_s':data.scenario.config['science']['as_of_s']}
