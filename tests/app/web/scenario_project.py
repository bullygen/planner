"""Exercise a public scenario's editable world, workspace graph, job and saved plots in a temporary installation."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.worker import run_worker
from planner.client import RemotePlanner
from planner.storage.local_project_store import ProjectStore
from sqlalchemy import URL

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture_api import api_session, credential


def prepare_inputs(ws, version, revision, fixture, options, label, input_refs=None):
    """Exercise the public preparation protocol with the installed script-worker fixture."""
    schema={'type':'object','required':['format_id','entities','bindings'],
            'properties':{'format_id':{'const':'aps-prepared-configurations-1.0'},'entities':{'type':'array'},
                          'bindings':{'type':'object'}}}
    configuration={'files':sorted(ws.state()['files']),'entrypoint':'main.py',
        'argv':['--prepare-inputs',json.dumps(options)],'environment':{},'inputs':input_refs or {},
        'outputs':{'project':{'path':'inputs.json','media_type':'application/json','max_bytes':2**20,'json_schema':schema}},
        'seed':42,'network':'none','disk_bytes':32*1024**2+3*sum(v['size_bytes'] for v in (input_refs or {}).values()),'log_bytes':8192}
    applied=ws.apply_script(version,revision,label,configuration)
    job=ws.submit_script(applied['workspace_version'],applied['script_request'],
        compute_budget={'cpu_count':1,'rss_bytes':512*1024**2,'wall_time_s':40,'cpu_time_s':35},
        environment={'id':'browser-script','revision':1})
    subprocess.run([sys.executable,'-I',Path(__file__).with_name('script_worker.py'),'--output',fixture,
                    '--job',job.job_id,'--output-name','project'],check=True)
    version=applied['workspace_version']
    preview=ws.preview_preparation(version,job.revision,job.job_id,'project')
    assert preview['status']=='ready',preview
    adopted=ws.accept_preparation(version,preview['request_id'])
    assert adopted['status']=='accepted',adopted
    return adopted


def install_tutorial_source(args, url, remote, pid, branch, revision, *, manifest=None):
    if args.from_knowledge:
        source = args.source.resolve().relative_to(Path.cwd()).as_posix()
        fixture = args.fixture/'copy-source.json'
        fixture.write_text(json.dumps({'project_id':pid, 'branch':branch, 'scenario':args.scenario, 'source':source}))
        subprocess.run(['build/tools/node-v26.13.1-linux-x64/bin/node', Path(__file__).with_name('scenario-screens.mjs'),
                        url, fixture, 'copy-source'], check=True)
    ws = remote.open_workspace(branch, revision)
    version = ws.state()['version']
    descriptor = args.source.with_name('aps-project.json')
    if descriptor.is_file():
        from aps_app.projects.code.project_manifest import declared_paths
        files = {path:(args.source.parent/path).read_text() for path in declared_paths(json.loads(descriptor.read_bytes()))}
        files['aps-project.json'] = descriptor.read_text()
    else:
        files = {'main.py': args.source.read_text()}
        if manifest is not None:
            files['aps-project.json'] = json.dumps(manifest, ensure_ascii=False)
    if args.from_knowledge:
        for path, text in files.items():
            assert ws.read_file(path)['text'] == text, path
    else:
        version = ws.save_files(version, files, request_key='code')['version']
    return ws, version


def submit(args, root, receipt):
    tutorial = runpy.run_path(str(args.source))
    descriptor = args.source.with_name('aps-project.json')
    manifest = json.loads(descriptor.read_bytes()) if descriptor.is_file() else tutorial['PROJECT_CODE']
    code = manifest['sections']['program']
    graph = code['graph_name']
    branch = 'observations'
    if args.soap_tables:
        target = root/'projects/model-inputs/models/soap/Files'
        target.mkdir(parents=True, exist_ok=True)
        for source in args.soap_tables.iterdir():
            if source.is_file() and not (target/source.name).exists():
                os.link(source, target/source.name)
    prepared=args.prepared_file is not None or any('prepared' in item for item in code['inputs'].values())
    flags=(['--resume'] if receipt.exists() else []) + (['--script-environment','--offline-pool'] if prepared else [])
    with api_session(args.fixture, *flags) as (url, session):
        result = session.post('/api/v1/projects', json={'title':args.title}).raise_for_status().json()
        pid, revision = result['project_id'], result['revision']
        with credential(session,pid,['read','edit','fork','run']) as token, RemotePlanner(
                url,project_id=pid,token=token,allow_insecure=True,timeout=45) as remote:
            remote.fork(revision,branch,request_key='branch')
            options = json.loads(args.options)
            if args.ephemeris:
                from planner.plugins.science.astrometry.ariadna_inputs import CATALOGUES
                import ariadna_data
                eop = args.eop or ariadna_data.catalogue_directory()/'EOPC04_14_IAU2000_62-now.cat'
                paths = {'ephemeris':args.ephemeris, 'eop':eop, **{key:eop.parent/key for key in CATALOGUES}}
                options['file_refs'] = {key:remote.upload_file(file, media_type=(
                    'application/octet-stream' if key=='ephemeris' else 'text/plain')).to_dict() for key,file in paths.items()}
            world_name=code['inputs']['world']['entity']
            if prepared:
                input_refs=options.pop('file_refs',{})
                if args.prepared_file:
                    input_refs['study']=remote.upload_file(args.prepared_file,media_type='application/json').to_dict()
                if input_refs:
                    from planner.domain import ArtifactRef,DataProduct
                    inputs=DataProduct(name='preparation-files',format_id='project-files',
                        artifacts={key:ArtifactRef.from_dict(value) for key,value in input_refs.items()})
                    revision=remote.configure(branch,revision,inputs.to_dict(),request_key='preparation-files')['revision']
                ws, version = install_tutorial_source(args, url, remote, pid, branch, revision, manifest=manifest)
                adopted=prepare_inputs(ws,version,revision,args.fixture,options,'prepare-world',input_refs)
                assert {v['entity'] for v in code['inputs'].values()}<=set(adopted['objects'])
                revision,version=adopted['revision'],adopted['workspace_version']
            elif 'project' in manifest['sections']:
                factory = manifest['sections']['project']['symbol'].split(':')[1]
                project = tutorial[factory](**options)
                objects = [item for item in project.get_items() if item.name != 'metadata']
            else:
                intent = tutorial['make_intent'](**options)
                world = tutorial['make_world'](intent)
                objects = [intent, world]
            if not prepared:
                assert world_name in {obj.name for obj in objects}
                for obj in objects:
                    revision = remote.configure(branch,revision,obj.to_dict(),request_key='configuration-'+obj.name)['revision']
                ws, version = install_tutorial_source(args, url, remote, pid, branch, revision)
            assert ws.validate(version,revision)['scope']=='selected_function_region'
            applied = ws.apply_workflow(version,revision,graph,request_key='apply')
            accepted = remote.workflow(branch,graph,revision=applied['revision'])
            assert accepted['source_text']==args.source.read_text() and set(accepted['entity']['steps']) <= set(accepted['source_map'])
            bindings = {alias:item['entity'] for alias,item in code['inputs'].items()}
            job = ws.submit_pipeline(applied['workspace_version'],bindings=bindings,
                compute_budget={'cpu_count':1,'rss_bytes':620000000, 'wall_time_s':args.job_seconds,
                                'cpu_time_s':args.job_seconds-2},request_key='submit')
            receipt.write_text(json.dumps(job.to_dict() | {'branch':branch,'world':world_name,'graph':graph,
                'nodes':list(accepted['source_map']),'external_generator':prepared,'scenario':args.scenario,'workspace':ws.workspace_id}))
            print(job.to_dict())


def compare(args, root, receipt, case):
    local = json.loads(args.stages.read_bytes())
    pid, jid = case['project_id'],case['job_id']
    directory = root/'projects'/pid
    with api_session(args.fixture,'--resume') as (_,session):
        api=f'/api/v1/projects/{pid}/jobs/{jid}'
        if args.job_record:
            workflow = session.get(f"/api/v1/projects/{pid}/branches/{case['branch']}/workflow",
                params={'revision':case['revision'], 'object_name':case['graph']}).raise_for_status().json()
            case['world'] = workflow['bindings']['world']
            case['nodes'] = list(workflow['source_map'])
        steps = session.get(api+'/result',timeout=40).raise_for_status().json()['result']['data']['steps']
        assert set(steps)==set(case['nodes']),list(steps)
        assert all(row['status']=='COMPLETE' for row in steps.values()), {k:v.get('error') for k,v in steps.items()}
        items = json.loads((directory/'runs'/jid/'output-project.json').read_bytes())['items']
        def materialized(entity, field):
            ref=entity.get('payload_refs',{}).get(field)
            return json.loads((directory/ref['relative_path']).read_bytes()) if ref else entity[field]
        for step, key, field in [('check','plan','actions'),('execute','execution','executed_actions'),
                                  ('measure','measurements','records'),('estimate','estimate','metrics'),
                                  ('auxiliary','auxiliary','records'),('auxiliary_events','auxiliary_events','metrics'),
                                  ('check_reference','reference_plan','actions'),('execute_reference','reference_execution','executed_actions'),
                                  ('measure_reference','reference_measurements','records'),('estimate_reference','reference_estimate','metrics')]:
            if key not in local:
                continue
            actual=items[steps[step]['output']['name']]
            values = materialized(actual,field)
            expected = local[key][field]
            if case.get('scenario')=='S04' and field=='records':
                def normalized_records(records,dataset,execution):
                    selection=dataset['provenance']['instrument_measurement']
                    assert selection['source_execution_name']==execution['name']
                    assert selection['analysis_schedule_hash']==dataset['schedule_hash']
                    ref=selection['input_ref']
                    native=execution['provenance']['model_results'][ref]
                    assert native['schedule_hash']==selection['source_schedule_hash']
                    output=[]
                    for row in records:
                        assert row['source_ref']==f"execution:{native['name']}:{dataset['schedule_hash']}:{row['measurement_id']}"
                        output.append({**row,'source_ref':(ref,native['schedule_hash'],dataset['schedule_hash'],row['measurement_id'])})
                    return output
                execution=items[steps['execute']['output']['name']]
                values=normalized_records(values,actual,execution)
                expected=normalized_records(expected,local[key],local['execution'])
            assert values==expected, (step,field)
        if case['scenario']=='S04':
            execution=items[steps['execute']['output']['name']]
            assert materialized(execution,'final_state')==local['execution']['final_state']
            for measure,infer,local_data,local_result in (
                ('measure','estimate','measurements','estimate'),
                ('auxiliary','auxiliary_events','auxiliary','auxiliary_events'),
            ):
                dataset=items[steps[measure]['output']['name']]
                solution=items[steps[infer]['output']['name']]
                assert dataset['provenance']['instrument_measurement']['seed']==local[local_data]['provenance']['instrument_measurement']['seed']
                assert materialized(solution,'inference')==local[local_result]['inference']
                assert solution['metric_units']==local[local_result]['metric_units']
        if case['scenario']=='S03':
            execution = items[steps['execute']['output']['name']]
            dataset = items[steps['measure']['output']['name']]
            solution = items[steps['estimate']['output']['name']]
            for saved, output, fields in (
                (execution, 'execution', ('telemetry',)),
                (dataset, 'measurements', ('arrays',)),
                (solution, 'estimate', ('inference', 'metric_units')),
            ):
                for field in fields:
                    assert materialized(saved,field)==local[output][field], (output,field)
        if case['scenario']=='S06':
            import hashlib
            from planner.storage.local_project_store import digest
            dataset=items[steps['dataset']['output']['name']]['manifest']
            training=items[steps['train']['output']['name']]
            benchmark=items[steps['compare']['output']['name']]
            assert digest({k:v for k,v in dataset.items() if k!='dataset_id'})==dataset['dataset_id']==benchmark['dataset_hash']
            for key in ('splits','family_splits','normalization','target_normalization','measured_by_split','episode_count','ranking_pair_count'):
                assert dataset[key]==local['dataset']['manifest'][key],key
            weights,=[ref for ref in training['artifacts'] if ref['role']=='model-weights']
            assert hashlib.sha256((directory/weights['relative_path']).read_bytes()).hexdigest()==weights['sha256']==benchmark['model_hash']==local['benchmark']['model_hash']
            records=materialized(benchmark,'records')
            assert len(records)==len(local['benchmark']['records'])==4
            assert benchmark['metrics']['passed'] == local['benchmark']['metrics']['passed']
            for actual,expected in zip(records,local['benchmark']['records'],strict=True):
                assert (actual['instance_id'],actual['split'],actual['family_id'])==(expected['instance_id'],expected['split'],expected['family_id'])
                for method in ('gds','learned'):
                    for key in ('structural_feasible','simulation_success','objectives','objective_units','violations'):
                        assert actual[method].get(key)==expected[method].get(key),(actual['family_id'],method,key)
                    assert actual[method]['wall_s']>0
                assert actual['learned']['search']['fallback']==expected['learned']['search']['fallback']
            page=session.get(api+'/benchmark',params={'step':'compare','limit':1},timeout=20).raise_for_status().json()
            assert len(page['rows'])==1 and page['next_offset']==1 and page['model_hash']==weights['sha256']
            assert not any(item['type']=='ModelRegistryEntry' for item in items.values())
            print('S06, совпадают веса, выборки, нормировки и парные физические исходы:',weights['sha256'])
        if case['scenario']=='S08':
            names={binding['input_ref'] for binding in items[case['world']]['data']['model_bindings']}
            telescope,=names
            native=items[telescope]['scenario']['config']['soap_payload']['geometry']
            panel=native['polygons']['parameters'][1]
            assert panel==local['execution']['schedule']['scenario']['config']['soap_payload']['geometry']['polygons']['parameters'][1]
            case['surface']={'model':telescope,'position':panel['position'],'normal':panel['normal'],'area':panel['area']}
            front=items[steps['search']['output']['name']]['results']['front']
            assert [(p['values'],p['objectives']) for p in front]==[
                (p['values'],p['objectives']) for p in local['search']['results']['front']]
            histories=[]
            for step,key in [('execute','execution'),('execute_reference','reference_execution')]:
                twin=items[steps[step]['output']['name']]
                rows=materialized(twin,'telemetry')
                assert rows == local[key]['telemetry'], step
                for field in ('final_state', 'telemetry_units', 'metrics', 'metric_units'):
                    assert materialized(twin,field) == local[key][field], (step,field)
                for field in ('torque_z','rw_1','quat_z','center_of_pressure_y'):
                    assert any(field in row for row in rows), (step, field)
                histories.append([(row['time_s'], row['torque_z']) for row in rows if 'torque_z' in row])
            assert histories[0]!=histories[1]
            for step, key in [('measure', 'measurements'), ('measure_reference', 'reference_measurements')]:
                dataset = items[steps[step]['output']['name']]
                assert materialized(dataset, 'arrays') == local[key]['arrays'], step
            for step, key in [('estimate', 'estimate'), ('estimate_reference', 'reference_estimate')]:
                solution = items[steps[step]['output']['name']]
                for field in ('inference', 'metric_units'):
                    assert materialized(solution, field) == local[key][field], (step, field)
        if case['scenario']=='S07':
            import hashlib
            bench=items[steps['comparison']['output']['name']]
            contracts={}
            for step,key in [('pretrain','base'),('scratch','scratch'),('adapt','adapted')]:
                training=items[steps[step]['output']['name']]
                ref,=[r for r in training['artifacts'] if r['role']=='external-state:weights']
                other,=[r for r in local[key]['artifacts'] if r['role']=='external-state:weights']
                assert hashlib.sha256((directory/ref['relative_path']).read_bytes()).hexdigest()==ref['sha256']==other['sha256']
                contract,=[r for r in training['artifacts'] if r['role']=='external-contract']
                contracts[key]=(contract,json.loads((directory/contract['relative_path']).read_bytes()))
            assert contracts['adapted'][1]['initial_model_contract']==contracts['base'][0]
            assert contracts['adapted'][1]['metadata']['total_updates']==contracts['scratch'][1]['metadata']['total_updates']==32
            for row,expected in zip(materialized(bench,'records'),local['benchmark']['records'],strict=True):
                assert row['instance_id']==expected['instance_id']
                for method in ('gds','graph','scratch','learned'):
                    for key in ('initial_status','original_slots','repairs','simulation_success','objectives','final_starts'):
                        assert row[method].get(key)==expected[method].get(key),(row['family_id'],method,key)
            assert bench['metrics']['passed']==local['benchmark']['metrics']['passed'] and bench['model_hash']==local['benchmark']['model_hash']
            print('S07, три файла весов, родитель адаптации и четыре метода совпали')
        if case.get('scenario') == 'S05' and local.get('transfers') and 'model_telemetry' in local:
            plan = items[steps['check']['output']['name']]
            execution = items[steps['execute']['output']['name']]
            assert materialized(execution,'final_state') == local['execution']['final_state']
            assert execution['provenance']['model_seeds'] == local['execution']['provenance']['model_seeds']
            models = execution['provenance']['model_results']
            assert models.keys() == local['model_telemetry'].keys()
            for model, model_result in models.items():
                child = items[model_result['name']]
                assert child['schedule']['checked_hash'] == model_result['schedule_hash']
                assert materialized(child, 'telemetry') == local['model_telemetry'][model], model
                controls = execution['provenance'].get('model_controls', {}).get(model, [])
                expected = local['execution']['provenance'].get('model_controls', {}).get(model, [])
                assert controls == expected, model
                for turn in (control for control in controls if control['kind'] == 'slew'):
                    native = next(row for row in child['provenance']['native_action_durations']
                                  if row['action_id'] == turn['name'])
                    assert native['is_observed'] and native['measurement_source'] == 'SOAP.OutputInfo.ACTUAL_DURATION'
                    assert native['native_reported_duration_s'] == turn['provenance']['native_duration']['native_reported_duration_s']
                    assert turn['duration_s'] + 1e-6 >= native['native_reported_duration_s']
            view = plan['diagnostics']['gds_search_view']
            origin = plan['diagnostics']['placement_source']
            assert origin in {'solver_assignment', 'physically_validated_gds_candidate'} and plan['status'] == 'FEASIBLE'
            assert plan['diagnostics']['gds_counters']['network_starts'] > 0
            placed = {row['goal_id']:row['start_s'] for row in materialized(plan,'actions')}
            contacts = []
            for row in view['goals']:
                if row['goal'] in local['transfers']:
                    assert row['size'] > 1
                    start = placed[row['goal']]
                    if origin == 'solver_assignment':
                        choice = next(v for v in row['values'] if v['index']==row['selected'])
                        assert choice['start_s'] == start
                    action = next(a for a in materialized(plan,'actions') if a['goal_id']==row['goal'])
                    report = local['transfers'][row['goal']]
                    assert report['status'] == 'DELIVERED'
                    assert all(p['observation_id'] in placed for p in report['products'])
                    contacts.append((row['goal'],row['size'],start,start+action['duration_s']))
            times = sorted((begin,end) for _,_,begin,end in contacts)
            assert len(times) == len(local['transfers']) and all(a[1] <= b[0] for a,b in zip(times,times[1:]))
            print('Common receiver, GDS domains and chosen UTC offsets (s)', contacts)
        if case.get('scenario') == 'S09':
            dataset = items[steps['measure']['output']['name']]
            case['as_of_s'] = dataset['scenario']['config']['science']['as_of_s']
            assert dataset['provenance']['record_availability_checked']
            actual = dataset['provenance']
            expected = local['measurements']['provenance']
            for field in ('rejected', 'station_realizations', 'station_error_model', 'visibility_convention', 'seed'):
                assert actual[field] == expected[field], field
            calls = actual['delay_model']['native_calls']
            local_calls = expected['delay_model']['native_calls']
            assert calls.keys() == local_calls.keys()
            for station, call in calls.items():
                other = local_calls[station]
                for field in ('model', 'upstream_commit', 'orbit_coverage', 'orbit_frame', 'baseline_convention', 'settings'):
                    assert call[field] == other[field], (station, field)
                assert {k:v['sha256'] for k,v in call['inputs'].items()} == {k:v['sha256'] for k,v in other['inputs'].items()}
            solution = items[steps['estimate']['output']['name']]
            assert solution['inference'] == local['estimate']['inference']
            records = local['measurements']['records']
            assert records and all(r['available_at_s']==max(v['received_at_s'] for v in r['receipts'].values()) for r in records)
            receipts=session.get(api+'/calendar/baselines', params={'step':'check','dataset':dataset['name']},timeout=30).raise_for_status().json()
            assert sum(pair['count'] for pair in receipts['pairs'])==len(records)
            for pair in receipts['pairs']:
                response=session.get(api+'/calendar/baselines',params={'step':'check','dataset':dataset['name'],
                    'a':pair['a'],'b':pair['b'],'limit':1},timeout=30).raise_for_status().json()
                matches=[r for r in records if (r['station_a'],r['station_b'])==(pair['a'],pair['b'])]
                assert response['records']==matches[:1] and response['convention']=='station_b_minus_station_a'
                assert response['next_offset']==(1 if len(matches)>1 else None)
                rejected=[r for r in expected['rejected'] if not r.get('baseline') or r['baseline']==[pair['a'],pair['b']]]
                assert response['rejection_count']==len(rejected) and response['rejections']==rejected[:1]
                assert response['next_rejection_offset']==(1 if len(rejected)>1 else None)
        if 'transfers' in local:
            assert steps['delivery']['output']['value']['transfers'] == local['transfers']
        catalog=session.get(api+'/calendar/series',params={'step':'check'},timeout=30).raise_for_status().json()['fields']
        case['fields']=[next(f['id'] for f in catalog if f['source']==source and f['id'].endswith(suffix))
                        for source,suffix in args.field]
        for (source, _), field_id in zip(args.field, case['fields'], strict=True):
            if 'transmitter_axes' in field_id:
                page = session.get(api+'/calendar/series', params={'step':'check','field':field_id,'line_context':'true'},
                                   timeout=30).raise_for_status().json()
                model = source.removeprefix('Исполнение, ')
                axis = json.loads(field_id.split('/values:number/',1)[1])[-1]
                samples = {(a['time_s'],a[axis]) for r in local['model_telemetry'][model]
                           for a in r.get('transmitter_axes',[]) if axis in a}
                points = {tuple(point) for group in page['groups'] for point in group['points'] if point[1] is not None}
                assert points and points <= samples and len({y for _,y in points}) > 1, (model,axis,points)
                print(model,axis,'range',min(y for _,y in points),max(y for _,y in points))
            for axis in ('az_rate_deg_s','el_rate_deg_s'):
                if not field_id.endswith('"'+axis+'"]'):
                    continue
                page=session.get(api+'/calendar/series',params={'step':'check','field':field_id,'line_context':'true'},
                                 timeout=30).raise_for_status().json()
                by_station={}
                telemetry = local.get('model_telemetry', {}).get(source.removeprefix('Исполнение, '), local['execution']['telemetry'])
                for row in telemetry:
                    for sample in row.get('axis_samples',[]):
                        by_station.setdefault(row['station_id'],set()).add((sample['time_s'],sample[axis]))
                assert len(page['groups'])==len(by_station)>0
                for group in page['groups']:
                    station=group['label'].split(', ')[-1]
                    samples=by_station[station]
                    points={tuple(pt) for pt in group['points'] if pt[1] is not None}
                    assert points and points<=samples
                    for extremum in (min,max):
                        assert extremum(y for _,y in points)==extremum(y for _,y in samples)
                    print(station,axis,'deg/s',min(y for _,y in points),max(y for _,y in points),'plotted',len(points))
        receipt.write_text(json.dumps(case))
        print('Matched library/queue stages:', list(local))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['submit','worker','board-worker','compare','world','schedule','edit','repair-contact','delivery-refusal','network','edited-world','edit-seed','inspect-ide','edit-collection','generator-error'])
    parser.add_argument('fixture',type=Path)
    parser.add_argument('--prepared-file',type=Path,help='Immutable input packet for a queued source preparation')
    parser.add_argument('--source',type=Path)
    parser.add_argument('--title')
    parser.add_argument('--from-knowledge', action='store_true', help='Copy the packaged program through the browser before applying its graph')
    parser.add_argument('--scenario',choices=['S01','S02','S03','S04','S05','S06','S07','S08','S09'])
    parser.add_argument('--soap-tables',type=Path)
    parser.add_argument('--ephemeris',type=Path)
    parser.add_argument('--eop',type=Path)
    parser.add_argument('--options',default='{}')
    parser.add_argument('--job-seconds',type=int,default=50)
    parser.add_argument('--job-record',type=Path,help='Run the previously submitted IDE job in this fixture')
    parser.add_argument('--stages',type=Path)
    parser.add_argument('--field',action='append',nargs=2,metavar=('SOURCE','ID_SUFFIX'))
    args=parser.parse_args()
    args.fixture=args.fixture.resolve()
    root=args.fixture/'data'
    # fixture_api's saved browser sessions use this DB in the private test installation.
    (root/'system').mkdir(parents=True,exist_ok=True)
    os.environ['APS_DATABASE_URL']=str(URL.create('sqlite',database=str(root/'system/jobs.sqlite')))
    receipt=args.fixture/'queued.json'
    if args.phase=='submit':
        if not args.source or not args.title or not args.scenario: parser.error('submit requires source, title, scenario')
        submit(args,root,receipt)
        return
    case=json.loads(receipt.read_text())
    if args.job_record:
        if args.phase not in ('worker','compare','world','schedule','inspect-ide','edit-collection','generator-error'):
            parser.error('--job-record requires a workspace job check')
        submission=json.loads(args.job_record.read_text())
        assert submission['project_id']==case['project_id']
        case={**case, **submission}
        if args.phase in ('compare','world','schedule','inspect-ide','edit-collection','generator-error'):
            receipt=args.fixture/(args.phase+'.json')
            receipt.write_text(json.dumps(case))
    elif args.phase in ('inspect-ide','edit-collection','generator-error'):
        parser.error(args.phase+' requires --job-record')
    if args.phase in ('worker','board-worker'):
        if args.phase=='board-worker':
            original=case
            case=json.loads((args.fixture/'board-job.json').read_text())
        jobs=JobManager(ProjectStore(root))
        current = jobs.get(case['job_id'])
        if 'graph_budget' in case:
            admitted = current['attributes']['compute_budget']
            assert all(admitted[key] == value for key, value in case['graph_budget'].items()), admitted
        if current['status']=='QUEUED':
            run_worker(root,once=True,job_id=case['job_id'],kind=current['execution_kind'],executor='offline-process',
                       pool_id='scenario-process' if (args.fixture/'script-environment.json').is_file() else None)
        row=jobs.get(case['job_id'])
        assert row['status']=='COMPLETE',(row['status'],row.get('error'))
        run = root/'projects'/row['project_id']/'runs'/row['id']
        outputs = json.loads((run/'output-project.json').read_bytes())['items']
        steps = outputs[row['result_name']]['data']['steps']
        if args.phase=='board-worker' and original['scenario']=='S04' and case.get('timed_goal')=='receiver-scan-1':
            plan = outputs[steps['schedule']['output']['name']]
            diagnostics = plan['diagnostics']
            assert plan['status']=='TIMEOUT' and diagnostics['stop_reason']=='physical_check_budget'
            failures = diagnostics['last_candidate_violations']
            reports = [v['observed'] for v in failures if v['code'] in
                       ('1796_SYSTEM_DELIVERY_LATE', '1381_SYSTEM_DELIVERY_NOT_DELIVERED') and v['observed'].get('products')]
            if reports:
                assert any(p['status']=='NOT_DELIVERED' or p['status']=='LATE' and p['received_at_s']>r['deadline_s']
                           for r in reports for p in r['products'])
            else:
                assert any(v['code']=='1417_SYSTEM_POINTING_GAP' and v['observed']['required_s']>v['observed']['available_s']
                           for v in failures)
                assert any(v['code']=='1384_SYSTEM_DELIVERY_UNKNOWN' and v['observed']['reason']=='sender_execution_unconfirmed'
                           for v in failures)
            assert steps['execute']['status']=='FAILED' and steps['measure']['status']=='SKIPPED'
            print('Last failed candidate', diagnostics['physical_checks'], [v['code'] for v in failures])
            return
        assert all(step['status']=='COMPLETE' for step in steps.values()), {
            name:step for name,step in steps.items() if step['status']=='FAILED'}
        if args.phase=='board-worker':
            trainer = original['scenario'] in ('S06', 'S07')
            assert row['execution_kind']==('trainer' if trainer else 'worker')
            assert row['operation']==('run_training_pipeline' if trainer else 'run_pipeline')
            runs=root/'projects'/original['project_id']/'runs'
            def observations(job):
                items=json.loads((runs/job/'output-project.json').read_bytes())['items']
                bench=next(i for i in items.values() if i['type']=='BenchmarkRun')
                return bench['model_hash'],[(r['family_id'],r['learned'].get('objectives')) for r in bench['records']]
            if trainer:
                assert observations(row['id'])==observations(original['job_id'])
            if 'timed_goal' in case:
                for job, duration in ((original['job_id'], case['previous_duration_s']), (row['id'], case['duration_s'])):
                    items=json.loads((runs/job/'output-project.json').read_bytes())['items']
                    steps=items[jobs.get(job)['result_name']]['data']['steps']
                    for step, field in (('check','actions'),('execute','executed_actions')):
                        values=items[steps[step]['output']['name']][field]
                        action,=[item for item in values if item['goal_id']==case['timed_goal']]
                        assert action['duration_s']==duration
                    if original['scenario']=='S05':
                        transfers=steps['delivery']['output']['value']['transfers']
                        expected_ids={action['goal_id'] for action in values if action['kind']=='system_transfer'}
                        assert expected_ids and set(transfers)==expected_ids
                        assert all(t['status']=='DELIVERED' for t in transfers.values())
                    if original['scenario']=='S04':
                        executed=items[steps['execute']['output']['name']]['executed_actions']
                        exposure,=[a for a in executed if a['goal_id']=='receiver-scan-1']
                        assert exposure['duration_s']==duration
            elif 'as_of_s' in case:
                def visibility_dataset(job_id):
                    items=json.loads((runs/job_id/'output-project.json').read_bytes())['items']
                    steps=items[jobs.get(job_id)['result_name']]['data']['steps']
                    return items[steps['measure']['output']['name']]
                initial=visibility_dataset(original['job_id'])
                revised=visibility_dataset(row['id'])
                cutoff=case['as_of_s']
                assert revised['scenario']['config']['science']['as_of_s']==cutoff
                assert 0 < len(revised['records']) < len(initial['records'])
                assert revised['records']==[r for r in initial['records'] if r['correlation_ready_s']<=cutoff]
                missing={(r['observation_id'],r['station_a'],r['station_b']) for r in initial['records'] if r['available_at_s']>cutoff}
                reasons=revised['provenance']['rejected']
                assert {(r['observation'],*r['baseline']) for r in reasons if r['reason']=='recordings_not_available'}==missing
            elif not trainer or original['scenario']=='S07' or 'measurement_seed' in case:
                def noise(jid):
                    directory=runs/jid
                    items=json.loads((directory/'output-project.json').read_bytes())['items']
                    result=items[jobs.get(jid)['result_name']]['data']['steps']['measure']['output']['name']
                    data=items[result]
                    return data['provenance']['l4_call']['seed']
                assert (noise(original['job_id']),noise(row['id']))==(42,case.get('measurement_seed',43))
    elif args.phase=='compare':
        if not args.stages or not args.field: parser.error('compare requires stages and a published field')
        compare(args,root,receipt,case)
    else:
        with api_session(args.fixture,'--resume') as (url,session):
            if args.phase=='delivery-refusal':
                receipt=args.fixture/'delivery-refusal.json'
            if args.phase=='repair-contact':
                refusal=json.loads((args.fixture/'board-job.json').read_bytes())
                assert case['scenario']=='S04' and refusal['timed_goal']=='receiver-scan-1'
                graph=session.get(f"/api/v1/projects/{case['project_id']}/branches/{case['branch']}/workflow",
                    params={'revision':refusal['revision'],'object_name':refusal['graph']}).raise_for_status().json()
                receipt=args.fixture/'delivery-refusal.json'
                receipt.write_text(json.dumps({**case,**refusal,'world':graph['bindings']['world']}))
            subprocess.run(['build/tools/node-v26.13.1-linux-x64/bin/node',Path(__file__).with_name('scenario-screens.mjs'),
                            url,receipt,args.phase],check=True)


if __name__=='__main__':
    main()
